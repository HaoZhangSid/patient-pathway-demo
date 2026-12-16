from __future__ import annotations

import asyncio
import json
import re
from copy import deepcopy
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

import openai
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .cases import SOURCE_QUEUE_VERSION, load_cases, _check_boundary
from .config import Settings
from .models import BoundFact, IngestRequest, SourceEnvelope
from .service import GeneratorService
from .projection import PROJECTION_VERSION, build_pathway, source_document_metadata
from .report_association import retained_report_versions
from .presentation import add_care_steps, PRESENTATION_VERSION, build_profile_items
from .patient_copy import voice_display_tree
from .contacts import published_contacts, validate_contact_request
from .patient_explanations import load_patient_explanations, patient_explanations_version
from .knowledge_admin import DraftStore, create_knowledge_admin_router
from .knowledge_media import create_knowledge_media_router
from .knowledge_publication import load_published_knowledge_snapshot
from .knowledge_matching import legacy_knowledge_context, rematch_legacy_knowledge
from .demo_state import build_demo_state, deliveries_for_run, new_run, resolve_run, switch_options
from . import hospital_changes
from .wording_review import approved_overrides, retain_overrides
from .source_coverage import recover_published_coverage, resolve_published_sources, manifest_digest
from .publication_display import PublishedDisplayCache, display_input_key
from .patient_content import detached_patient_history_projection, refresh_published_fulfillment_relations
from .patient_visibility import (remove_source_only_projection_references,
                                 remove_source_only_track_facts, source_only_ids_in_view)
from .playback import build_source_playback_view, source_playback_id, source_playback_steps
from .access import DemoBasicAuthMiddleware

# 已放弃的演示病例：数据保留，医护端选择列表不显示。
RETIRED_CASES = frozenset({"type1-diabetes"})


def _activity_facts(view: dict) -> list[dict]:
    """Return the exact fact rows already present in a published view."""
    by_id: dict[str, dict] = {}
    for track in view.get("tracks", []):
        for activity in track.get("activities", []):
            for fact in activity.get("facts", []):
                fact_id = fact.get("fact_id")
                if not fact_id:
                    return []
                previous = by_id.get(fact_id)
                if previous is not None and previous != fact:
                    return []
                by_id[fact_id] = fact
    return list(by_id.values())


def _patient_view_copy(view: dict) -> dict:
    """Return a detached patient-safe copy without changing the stored snapshot."""
    patient_view = deepcopy(view)
    source_only_ids = source_only_ids_in_view(patient_view)
    # The health profile is a separate, conservative allowlist projection.
    # It may include useful long-term conditions/devices/allergy facts even
    # when those facts are not suitable as narrative for a particular event.
    profile_items = build_profile_items(patient_view)
    # The event-level candidate is clinician review material, never patient
    # content. Published snapshots are already stripped at write time; this
    # guard also protects legacy snapshots and read-only previews.
    patient_view.pop("patient_content_candidate", None)
    # Published snapshots keep the full approved event model for audit and
    # replay. Patients receive only the stable History projection.
    history = detached_patient_history_projection(patient_view)
    if history is not None:
        patient_view["patient_content"] = history
    else:
        patient_view.pop("patient_content", None)
    original_activity_ids = {activity.get("id") for track in patient_view.get("tracks", [])
                             for activity in track.get("activities", []) if activity.get("id")}
    original_track_ids = {track.get("id") for track in patient_view.get("tracks", []) if track.get("id")}
    if remove_source_only_track_facts(patient_view, source_only_ids):
        remaining_activity_ids = {activity.get("id") for track in patient_view.get("tracks", [])
                                  for activity in track.get("activities", []) if activity.get("id")}
        remaining_track_ids = {track.get("id") for track in patient_view.get("tracks", []) if track.get("id")}
        remove_source_only_projection_references(
            patient_view, source_only_ids,
            original_activity_ids - remaining_activity_ids,
            original_track_ids - remaining_track_ids,
        )
        # Rebuild every derived patient summary after filtering so old saved
        # overview cards cannot keep text that was removed from the facts.
        if patient_view.get("patient_id"):
            for track in patient_view.get("tracks", []):
                for activity in track.get("activities", []):
                    activity.setdefault("phase", "other")
            if not isinstance(patient_view.get("summary"), dict):
                patient_view["summary"] = {}
            add_care_steps(patient_view)
    _ensure_profile_projection(patient_view)
    patient_view["patient_summary"]["profile_items"] = profile_items
    for track in patient_view.get("tracks", []):
        for activity in track.get("activities", []):
            activity.pop("history", None)
            activity.pop("identity_aliases", None)
    patient_view.get("last_update", {}).pop("change_details", None)
    patient_view.pop("generation", None)
    # 首页卡、步骤、列表和详情的显示文字最后统一经过同一套患者口吻规则；
    # 证据原文、医院原话和来源文档不在整理范围内。
    voice_display_tree(patient_view.get("patient_summary"))
    voice_display_tree(patient_view.get("patient_content"))
    for track in patient_view.get("tracks", []):
        for key in ("journey", "steps"):
            voice_display_tree(track.get(key))
        for activity in track.get("activities", []):
            voice_display_tree(activity.get("patient_display"))
    return patient_view


def _ensure_profile_projection(view: dict) -> dict:
    """Backfill the health-profile field on a detached display view.

    Health profile items were added after some published snapshots were saved.
    Patient responses and playback must still expose the same field without
    rewriting the stored clinical snapshot or treating missing data as a fact.
    """
    if not isinstance(view, dict):
        return view
    summary = view.get("patient_summary")
    if not isinstance(summary, dict):
        summary = {}
        view["patient_summary"] = summary
    if not isinstance(summary.get("profile_items"), list):
        summary["profile_items"] = build_profile_items(view)
    return view


def _playback_id(patient_id: str, kind: str = "published") -> str:
    return f"{patient_id}:{kind}-history:v1"


def _has_confirmed_activity_edit(view: dict, activity: dict, store, patient_id: str) -> bool:
    """Whether splitting this published activity would orphan an approved edit."""
    activity_id = activity.get("id")
    field_values = {field: activity.get(field) for field in ("title", "patient_explanation")}
    approved = {row["proposal_id"] for row in store.proposal_history(patient_id)
                if row.get("status") == "approved"}
    return any(row.get("proposal_id") in approved
               and row.get("activity_id") == activity_id
               and field_values.get(row.get("field") or "title") == row.get("new_title")
               for row in store.proposal_edits(patient_id))


def _reproject_published_view(patient_id: str, view: dict, store, knowledge_snapshot: dict,
                              *, coverage=None, historical_evidence=None, approved_edits=None) -> dict | None:
    """只读重整已发布的预约身份；其它事项及医疗发布历史保持原样。"""
    if view.get("summary", {}).get("projection_version") == PROJECTION_VERSION:
        return view
    facts_data = _activity_facts(view)
    if not facts_data:
        return None
    fact_keys = {fact.get("source_key") for fact in facts_data}
    if coverage is None:
        from .publication_reads import VerifiedPublicationReads
        coverage, historical_evidence = VerifiedPublicationReads().read(view, store.source_history(patient_id),
            history_loader=lambda: store.published_history(patient_id),
            relation_facts=store.approved_relation_facts(patient_id, view))
    if not coverage.complete:
        return None
    # 已接收不等于已成功提取和发布。没有发布事实的来源（包括提取失败
    # 的文档）不能在重整时作为新的完成证据或内容进入患者页面。
    source_rows = coverage.current_sources
    source_by_key = {row.get("key"): row for row in source_rows}
    if len(source_by_key) != len(source_rows) or not fact_keys.issubset(source_by_key):
        return None
    bound_facts: list[BoundFact] = []
    for raw in facts_data:
        source = source_by_key.get(raw.get("source_key"))
        if source is None:
            return None
        source_identity = source.get("identity") or {}
        if (raw.get("source_revision") != source.get("revisionId")
                or tuple(raw.get("source_identity") or ()) != (
                    source_identity.get("systemId"), source_identity.get("sourcePatientId"),
                    source_identity.get("recordId"))):
            return None
        try:
            bound_facts.append(BoundFact.model_validate(raw))
        except (TypeError, ValueError):
            return None
    try:
        envelopes = [SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields
                                                    if key in row}) for row in source_rows]
        cutoff = datetime.fromisoformat(view["as_of"].replace("Z", "+00:00"))
        for row, envelope in zip(source_rows, envelopes):
            # 来源库可能已经向前推进。即使错误的旧上下文列出这个键，
            # 旧发布截止点之后收到或生效的资料也不能借重整提前出现。
            times = [envelope.authoredAt, row.get("received_at"), envelope.revisionEffectiveAt]
            if any(datetime.fromisoformat(value.replace("Z", "+00:00")) > cutoff
                   for value in times if value):
                return None
        rebuilt = build_pathway(patient_id, bound_facts, envelopes,
                                as_of=view["as_of"], version=view["version"],
                                previous=view, issues=deepcopy(view.get("issues", [])),
                                knowledge_snapshot=knowledge_snapshot, coverage=coverage,
                                historical_evidence=historical_evidence or (), build_audit=False)
    except (KeyError, TypeError, ValueError):
        return None

    old_activities = [activity for track in view.get("tracks", [])
                      for activity in track.get("activities", [])]
    new_activities = [activity for track in rebuilt.get("tracks", [])
                      for activity in track.get("activities", [])]
    signature = lambda activity: frozenset(fact.get("fact_id") for fact in activity.get("facts", []))
    old_by_fact, new_by_fact = {}, {}
    for index, activity in enumerate(old_activities):
        for fact_id in signature(activity):
            if not fact_id or fact_id in old_by_fact:
                return None
            old_by_fact[fact_id] = index
    for index, activity in enumerate(new_activities):
        for fact_id in signature(activity):
            if not fact_id or fact_id in new_by_fact:
                return None
            new_by_fact[fact_id] = index
    # 规则更新只能改变归组。遗漏、添加或改写任何一条医疗事实都不能
    # 混入这条只读展示路径，更不能从当前待审核来源补齐。
    if set(old_by_fact) != set(new_by_fact):
        return None
    expected_facts = {fact.fact_id: fact.model_dump(mode="json") for fact in bound_facts}
    for activity in new_activities:
        for fact in activity.get("facts", []):
            try:
                if BoundFact.model_validate(fact).model_dump(mode="json") != expected_facts[fact["fact_id"]]:
                    return None
            except (KeyError, TypeError, ValueError):
                return None

    # 由共有事实连接新旧卡片，能同时识别一拆多、多并一和准备说明
    # 分离；不会逐张旧卡修复一半后遗漏其它属于同一预约的旧卡。
    remaining = set(range(len(old_activities)))
    components = []
    while remaining:
        old_indexes, new_indexes = {remaining.pop()}, set()
        pending = list(old_indexes)
        while pending:
            old_index = pending.pop()
            for fact_id in signature(old_activities[old_index]):
                new_index = new_by_fact[fact_id]
                if new_index in new_indexes:
                    continue
                new_indexes.add(new_index)
                for related_id in signature(new_activities[new_index]):
                    related = old_by_fact[related_id]
                    if related not in old_indexes:
                        old_indexes.add(related)
                        remaining.discard(related)
                        pending.append(related)
        components.append(([old_activities[index] for index in sorted(old_indexes)],
                           [new_activities[index] for index in sorted(new_indexes)]))

    overrides = approved_overrides(view, store, patient_id, edits=approved_edits)
    pending_statuses = {"booked", "planned", "ordered", "conditional", "active"}
    replacements, refresh_issues = [], []
    track_ids = {track["id"] for track in view.get("tracks", [])}
    for old_members, new_members in components:
        if {signature(activity) for activity in old_members} == {signature(activity) for activity in new_members}:
            # 身份集合没有变，保留原对象全部内容，不能顺便重判状态、
            # 时间、人工表达或历史。
            continue
        component_facts = [fact for activity in old_members for fact in activity.get("facts", [])]
        if not any(fact.get("fact_type") == "appointment" for fact in component_facts):
            continue
        split_is_safe = True
        for old in old_members:
            children = [new for new in new_members if signature(old).intersection(signature(new))]
            if len(children) < 2:
                continue
            appointments = [fact for fact in old.get("facts", []) if fact.get("fact_type") == "appointment"]
            # 已完成电话与其旧预约不能因为显示规则更新重新拆成两通电话。
            # 拆分仅限确有多个仍待执行预约的旧错误合卡；有效多卡合一
            # 则由新投影的准确预约身份和完成证据负责判断。
            starts = {fact.get("scheduled_start") for fact in appointments if fact.get("scheduled_start")}
            explicit_ids = {fact.get("explicit_id") for fact in appointments if fact.get("explicit_id")}
            if (len(appointments) < 2
                    or any(fact.get("status") not in pending_statuses for fact in appointments)
                    or any(fact.get("status") in {"completed", "performed", "final"}
                           and fact.get("fact_type") != "appointment" for fact in old.get("facts", []))
                    or len(starts) < 2 and len(explicit_ids) < 2):
                split_is_safe = False
                break
        if not split_is_safe:
            continue
        changed_overrides = [{"activity_id": old.get("id"), "fact_ids": sorted(signature(old)),
                              "saved_wording": deepcopy(overrides[signature(old)])}
                             for old in old_members if signature(old) in overrides
                             and not any(signature(old) == signature(new) for new in new_members)]
        old_tracks = {old.get("track_id") for old in old_members}
        new_tracks = {new.get("track_id") for new in new_members}
        episodes = {fact.get("episode_id") for fact in component_facts if fact.get("episode_id")}
        formal_booking = any(fact.get("fact_type") == "appointment" and fact.get("explicit_id")
                             and source_by_key[fact["source_key"]].get("sourcePayload", {}).get("recordType") == "HospitalArrangement"
                             and source_by_key[fact["source_key"]].get("sourcePayload", {}).get("arrangementId") == fact["explicit_id"]
                             for fact in component_facts)
        # general 是未具体分类，不是另一种临床身份。已发布事实同属一个
        # 明确episode、且新规则已核验唯一正式预约时，可把通知归回该路径；
        # 不允许借此跨到另一条具体疾病路径或另一段episode。
        generic_into_specific = (len(new_members) == len(new_tracks) == len(episodes) == 1
                                 and "general" not in new_tracks and formal_booking
                                 and old_tracks.issubset(new_tracks | {"general"}))
        track_conflict = (not new_tracks.issubset(track_ids)
                          or (old_tracks != new_tracks and not generic_into_specific)
                          or len(episodes) > 1)
        old_ids = {old.get("id") for old in old_members}
        unresolved_references = [old_id for old_id in old_ids
                                 if len([new for new in new_members if signature(next(old for old in old_members if old.get("id") == old_id)).intersection(signature(new))]) != 1
                                 and any(relation.get("activity_id") == old_id
                                         for activity in old_activities if activity.get("id") not in old_ids
                                         for relation in activity.get("relationships", []))]
        if unresolved_references:
            refresh_issues.append({"code": "published_activity_reference_conflict",
                "old_activity_ids": sorted(old_ids), "new_activity_ids": [new.get("id") for new in new_members],
                "old_fact_sets": [sorted(signature(old)) for old in old_members],
                "new_fact_sets": [sorted(signature(new)) for new in new_members],
                "saved_wording": [], "message": "其它事项仍引用这张卡，拆分后的目标无法唯一确认；已保留原已发布内容。"})
            continue
        if changed_overrides or track_conflict:
            refresh_issues.append({
                "code": "published_wording_identity_conflict" if changed_overrides else "published_track_identity_conflict",
                "old_activity_ids": [old.get("id") for old in old_members],
                "new_activity_ids": [new.get("id") for new in new_members],
                "old_fact_sets": [sorted(signature(old)) for old in old_members],
                "new_fact_sets": [sorted(signature(new)) for new in new_members],
                "saved_wording": changed_overrides,
                "message": "这组事项的展示身份需要确认，已保留原已发布内容；没有把人工表达自动分配给扩大或拆开的事项。",
            })
            continue
        replacements.append((old_members, new_members))

    if not replacements and not refresh_issues:
        return None
    result = deepcopy(view)
    replaced_ids = {old["id"] for old_members, _ in replacements for old in old_members}
    replaced_fact_ids = {fact_id for old_members, _ in replacements
                         for old in old_members for fact_id in signature(old)}
    replacement_ids = {new["id"] for _, new_members in replacements for new in new_members}
    if replacement_ids.intersection(old["id"] for old in old_activities if old["id"] not in replaced_ids):
        return None
    original_facts = {fact["fact_id"]: fact for fact in facts_data}
    for track in result.get("tracks", []):
        track["activities"] = [activity for activity in track.get("activities", [])
                               if activity.get("id") not in replaced_ids]
    for old_members, new_members in replacements:
        for new in new_members:
            activity = deepcopy(new)
            activity["facts"] = [deepcopy(original_facts[fact["fact_id"]]) for fact in activity.get("facts", [])]
            activity.pop("history", None)
            # 仅把唯一归到这张新卡的旧身份带回。一个旧合卡拆成多个目标时
            # 不能复制旧别名，让已经打开的详情随机指向一个子项。
            aliases = set(activity.get("identity_aliases", []))
            for old in old_members:
                matches = [candidate for candidate in new_members if signature(old).intersection(signature(candidate))]
                if len(matches) == 1 and matches[0] is new:
                    aliases.update(old.get("identity_aliases", []))
            activity["identity_aliases"] = sorted(aliases)
            if signature(activity) in overrides:
                values = deepcopy(overrides[signature(activity)])
                activity.update(values)
                activity["patient_wording_overrides"] = values
            result_track = next(track for track in result["tracks"] if track["id"] == activity["track_id"])
            result_track["activities"].append(activity)
    affected_tracks = {activity.get("track_id") for old_members, new_members in replacements
                       for activity in [*old_members, *new_members]}
    # 卡片可由general归回已确认路径；阶段汇总也必须从同一批已发布事实
    # 重算，不能让正确的新预约挂在过时的护理阶段标题下。
    from .projection import _track_state
    for track in result.get("tracks", []):
        if track["id"] in affected_tracks and track.get("activities"):
            track["activities"].sort(key=lambda activity: (
                activity.get("clinical_time") or "", activity.get("planned_start") or "", activity["id"]))
            track["status"], track["current_stage"] = _track_state(track["id"], track["activities"], view["as_of"])
            track["episode_ids"] = sorted({episode for activity in track["activities"] for episode in activity.get("episode_ids", [])})
    result["tracks"] = [track for track in result.get("tracks", []) if track.get("activities") or track["id"] not in affected_tracks]
    result["next_actions"] = [action for action in view.get("next_actions", [])
                               if action.get("activity_id") not in replaced_ids
                               and action.get("fact_id") not in replaced_fact_ids
                               and not set(action.get("fact_ids", [])) & replaced_fact_ids]
    result["next_actions"].extend(action for action in rebuilt.get("next_actions", [])
                                  if action.get("activity_id") in replacement_ids)
    result.setdefault("summary", {})["activity_count"] = sum(
        len(track.get("activities", [])) for track in result.get("tracks", []))
    result["summary"]["active_tracks"] = [track["id"] for track in result["tracks"] if track.get("status") == "active"]
    result["summary"]["projection_refresh_version"] = PROJECTION_VERSION
    result["summary"]["projection_refresh_applied_components"] = len(replacements)
    result["summary"]["projection_refresh_blocked_components"] = len(refresh_issues)
    if refresh_issues:
        result["projection_refresh_issues"] = deepcopy(view.get("projection_refresh_issues", [])) + refresh_issues
    return result


class DemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    patient_id: str | None = None
    reset: bool = False
    scenario_id: str | None = None
    run_id: str | None = None
    catalog_signature: str | None = None


class HospitalChangeRequest(BaseModel):
    """演示中医院系统发来的一次变化；默认需医护确认，可选择自动发布。"""
    model_config = ConfigDict(extra="forbid")
    patient_id: str | None = None
    run_id: str | None = None
    type: Literal["reschedule", "cancel", "create", "correction"]
    record_key: str | None = None
    correction_key: str | None = None
    scheduled_start: str | None = Field(default=None, max_length=40)
    scheduled_end: str | None = Field(default=None, max_length=40)
    arrival_time: str | None = Field(default=None, max_length=40)
    location: str | None = Field(default=None, max_length=300)
    title: str | None = Field(default=None, max_length=200)
    preparation: str | None = Field(default=None, max_length=1000)
    reason: str | None = Field(default=None, max_length=300)
    auto_publish: bool = False


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_id: str
    note: str | None = None
    reviewer: str = "demo_clinician"
    expected_edit_count: int | None = Field(default=None, ge=0)


class ReviewEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_id: str
    activity_id: str
    field: str | None = None
    value: str | None = None
    title: str | None = None
    patient_explanation: str | None = None
    expected_title: str | None = None
    expected_patient_explanation: str | None = None
    event_id: str | None = None
    expected_copy_revision: int | None = Field(default=None, ge=1)
    note: str | None = None
    reviewer: str = "demo_clinician"


class ContactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    route_id: str = Field(min_length=1, max_length=80)
    activity_id: str | None = Field(default=None, max_length=120)
    report_id: str | None = Field(default=None, min_length=1, max_length=160)
    report_revision: str | None = Field(default=None, min_length=1, max_length=240)
    medication_gap_id: str | None = Field(default=None, min_length=1, max_length=160)
    medication_gap_revision: str | None = Field(default=None, min_length=1, max_length=240)
    message: str = Field(default="", max_length=1000)


class AssistantMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class AssistantFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=1000)


class PatientLanguage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: str = Field(max_length=5)


class OnDemandTranslation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lang: str = Field(max_length=5)
    texts: list[str] = Field(max_length=120)


class AssistantContext(BaseModel):
    """患者从哪张卡片、哪个词点进来问的（可选）。"""
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=300)
    step_id: str = Field(default="", max_length=160)
    kind: str = Field(default="", max_length=20)
    term: str = Field(default="", max_length=80)


class AssistantPlayback(BaseModel):
    """在“就诊流程回顾”里提问：助手只依据回看当前这一步患者看到的内容回答。"""
    model_config = ConfigDict(extra="forbid")
    mode: Literal["published", "source"] = "source"
    step: int = Field(ge=0, le=500)
    playback_id: str | None = Field(default=None, max_length=300)


class AssistantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messages: list[AssistantMessage] = Field(min_length=1, max_length=20)
    lang: str = Field(default="en", max_length=5)
    context: AssistantContext | None = None
    playback: AssistantPlayback | None = None


def create_app(settings: Settings | None = None, service: GeneratorService | None = None, *, case_catalog: dict | None = None, knowledge_store: DraftStore | None = None):
    settings = settings or Settings.load()
    service = service or GeneratorService(settings)
    cases = case_catalog if case_catalog is not None else load_cases()
    jobs, busy, tasks = {}, set(), set()
    published_display_cache = PublishedDisplayCache()

    # 发布后按患者账号上的语言在后台翻译新内容；译好之前页面不把这次更新当作“新推送”。
    # 记录每位患者每种语言已经译好的发布版本（重启后重新核对，已译句子都在缓存里，很快）。
    translation_ready: dict[tuple[str, str], object] = {}
    translation_inflight: set[tuple[str, str]] = set()
    translation_retry_after: dict[tuple[str, str], float] = {}

    publication_memo: dict[str, tuple] = {}

    def publication_translation_texts(patient_id: str) -> list[str]:
        """需要译文的已发布句子：就诊路径内容加通知（推送卡和更新页）。后台翻译和页面取译文共用这一份清单。"""
        # 同一版发布、同一批通知时清单不变；不必每次打开页面都重建整份路径。
        marker = content_marker(patient_id)
        if marker is not None and publication_memo.get(patient_id, (None,))[0] == marker:
            return list(publication_memo[patient_id][1])
        texts = build_publication_translation_texts(patient_id)
        if marker is not None:
            publication_memo[patient_id] = (marker, tuple(texts))
        return texts

    def build_publication_translation_texts(patient_id: str) -> list[str]:
        from .content_translation import collect_display_texts, collect_notification_texts, collect_texts
        view = published_patient_view(patient_id)
        notifications = service.store.notification_snapshot(patient_id)["notifications"]
        return list(dict.fromkeys(collect_texts(view) + collect_display_texts(view) + collect_notification_texts(notifications)))

    extended_inflight: set[tuple[str, str]] = set()
    extended_ready: dict[tuple[str, str], object] = {}
    ui_literals_holder: dict[str, frozenset] = {}

    def translatable_text(value) -> bool:
        """值得翻译的显示文字：有英文字母，不是编号、网址、日期或代码。"""
        if not isinstance(value, str):
            return False
        text = value.strip()
        if not (2 <= len(text) <= 1500) or not re.search(r"[A-Za-z]{2}", text):
            return False
        if re.match(r"^(?:https?:|/|data:|#)", text) or re.fullmatch(r"[\w.:/#-]+", text) and not re.fullmatch(r"[A-Z][a-z]+", text):
            return False
        return not re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ][\d:.+-Z]*", text)

    def display_strings(value, out: list[str], skip=re.compile(r"(?:^|_)(?:id|ids|key|keys|hash|url|href|image|src|pattern|schema|version|resource|endpoint)$|Id$|Key$|Hash$|Url$", re.I), name: str = "") -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if not skip.search(str(key)):
                    display_strings(item, out, skip, str(key))
        elif isinstance(value, list):
            for item in value:
                display_strings(item, out, skip, name)
        elif isinstance(value, str):
            # 原始病历按行显示和翻译：整篇太长，也无法逐句核对数字和否定。
            for line in value.splitlines() if "\n" in value else [value]:
                # 去重在收集完后统一做（列表里逐个查重在几千句时很慢）。
                if translatable_text(line):
                    out.append(line.strip())

    extended_memo: dict[str, tuple] = {}

    def content_marker(patient_id: str):
        """同一版发布、同一批通知时，患者能看到的内容不变。"""
        try:
            notifications = service.store.notification_snapshot(patient_id)["notifications"]
            return (patient_id, service.store.publication_state(patient_id)["version"],
                    tuple(item.get("notification_id") for item in notifications))
        except Exception:
            return None

    def extended_translation_texts(patient_id: str) -> list[str]:
        marker = content_marker(patient_id)
        if marker is not None and extended_memo.get(patient_id, (None,))[0] == marker:
            return list(extended_memo[patient_id][1])
        texts = build_extended_translation_texts(patient_id)
        if marker is not None:
            extended_memo[patient_id] = (marker, tuple(texts))
        return texts

    def build_extended_translation_texts(patient_id: str) -> list[str]:
        """推送卡和首页以外、患者点开才看到的内容：原始病历（逐行）、院区路线、词条讲解、一般流程、知识库讲解，
        以及每条通知当时分享的步骤或报告。"""
        texts: list[str] = []
        from .content_translation import place_names
        # 机构和院区名称单独翻译，供各句译文统一替换名称。
        texts.extend(place_names())
        view = published_patient_view(patient_id)
        # 已发布内容里的全部显示文字（含服务器生成的状态、角色、报告标签），以及原始病历。
        display_strings({key: value for key, value in view.items() if key != "source_documents"}, texts)
        display_strings(view.get("source_documents") or {}, texts)
        # 联系页的医护团队名称、请求按钮和已发送请求的状态也在这里：页面打开时不用先显示英文再补翻。
        for loader in (lambda: published_sources(patient_id), provider_sites, health_centre_contacts, term_help, typical_pathways,
                       lambda: load_patient_explanations(snapshot_store=knowledge_drafts.snapshots),
                       lambda: patient_contacts(patient_id)):
            try:
                result = loader()
                display_strings(json.loads(result.body) if hasattr(result, "body") else result, texts)
            except Exception:  # 某一类暂时读不到时，其余照常翻译
                continue
        # 每条通知点开后显示的是当时分享的那一版步骤或报告（可能和现在不同），一起翻译。
        try:
            notifications = service.store.notification_snapshot(patient_id)["notifications"]
        except Exception:
            notifications = []
        for item in notifications:
            notification_id = item.get("notification_id")
            for loader in (lambda: patient_notification_activity(patient_id, notification_id),
                           lambda: patient_notification_report(patient_id, notification_id)):
                try:
                    display_strings(loader(), texts)
                except Exception:  # 这条通知没有对应的步骤或报告
                    continue
        return list(dict.fromkeys(texts))

    def patient_ui_literals() -> frozenset:
        """患者页脚本和 HTML 外壳里写死的界面文字。界面词表漏掉的句子也可以按需翻译，但只限这份固定清单。"""
        if "ui" not in ui_literals_holder:
            from .ui_literals import patient_ui_literals as read_ui_literals
            ui_literals_holder["ui"] = read_ui_literals(Path(__file__).resolve().parent / "web")
        return ui_literals_holder["ui"]

    async def translate_extended(patient_id: str, lang: str, version) -> None:
        from .content_translation import translate_missing
        key = (patient_id, lang)
        if key in extended_inflight:
            return
        extended_inflight.add(key)
        try:
            await translate_missing(service.store, settings, extended_translation_texts(patient_id), lang, patient_id)
            extended_ready[key] = version
        except asyncio.CancelledError:
            raise
        except Exception:  # 失败时下一次发布或切换语言再试；页面仍会按需补翻
            pass
        finally:
            extended_inflight.discard(key)

    async def translate_publication(patient_id: str, lang: str) -> None:
        from .content_translation import translate_missing
        key = (patient_id, lang)
        if key in translation_inflight:
            return
        translation_inflight.add(key)
        try:
            version = service.store.publication_state(patient_id)["version"]
            if version is None:
                return
            texts = publication_translation_texts(patient_id)
            await translate_missing(service.store, settings, texts, lang, patient_id)
            translation_ready[key] = version
            translation_retry_after.pop(key, None)
            # 推送只等首屏内容；点开才看到的内容另起后台任务慢慢翻，不拖住下一次推送。
            if extended_ready.get(key) != version:
                extended = asyncio.create_task(translate_extended(patient_id, lang, version))
                tasks.add(extended)
                extended.add_done_callback(tasks.discard)
        except asyncio.CancelledError:
            raise
        except Exception:  # 模型暂时不可用：一分钟后再试；页面最多等一会儿就先显示英文
            translation_retry_after[key] = asyncio.get_running_loop().time() + 60
        finally:
            translation_inflight.discard(key)

    def schedule_publication_translation(patient_id: str, lang: str) -> None:
        task = asyncio.create_task(translate_publication(patient_id, lang))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def watch_publication_translations() -> None:
        from .content_translation import LANGUAGES
        while True:
            await asyncio.sleep(3)
            try:
                now = asyncio.get_running_loop().time()
                for patient_id, lang in service.store.patient_languages().items():
                    key = (patient_id, lang)
                    if lang not in LANGUAGES or key in translation_inflight or translation_retry_after.get(key, 0) > now:
                        continue
                    version = service.store.publication_state(patient_id)["version"]
                    if version is not None and translation_ready.get(key) != version:
                        schedule_publication_translation(patient_id, lang)
            except asyncio.CancelledError:
                raise
            except Exception:  # 读库偶尔失败时下一轮再查
                continue

    @asynccontextmanager
    async def lifespan(app):
        watcher = asyncio.create_task(watch_publication_translations())
        tasks.add(watcher)
        watcher.add_done_callback(tasks.discard)
        yield
        for task in list(tasks): task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await service.close()

    app = FastAPI(title="Patient pathway generator", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        DemoBasicAuthMiddleware,
        username=settings.demo_access_username,
        password=settings.demo_access_password,
    )
    app.state.service = service
    knowledge_drafts = knowledge_store or DraftStore()
    app.state.knowledge_drafts = knowledge_drafts
    app.include_router(create_knowledge_admin_router(knowledge_drafts, service.store), prefix="/api/knowledge/admin")
    app.include_router(create_knowledge_media_router(), prefix="/api/knowledge/admin")

    def case_or_404(case_id):
        if case_id not in cases: raise HTTPException(404, "Unknown case")
        return cases[case_id]

    def require_review_finished(patient_id):
        if service.store.pending_proposal(patient_id):
            raise HTTPException(409, "Publish or reject the current update before receiving another record.")

    def record_patient_name(patient_id):
        case = next((item for item in cases.values() if item.patient_id == patient_id), None)
        return case.name if case else patient_id

    def require_baseline_context(patient_id):
        run = service.store.demo_run(patient_id)
        if run:
            if run["mode"] in {"scenario", "change_branch"}:
                raise ValueError("This change scenario is a separate care story. Reset this patient before continuing or importing the baseline story.")
            return
        saved = service.store.last_view(patient_id) or {}
        if saved.get("demo_context", {}).get("kind") in {"scenario", "change_branch"}:
            raise ValueError("This change scenario is a separate care story. Reset this patient before continuing or importing the baseline story.")

    def start_job(patient_id, operation, *, run_id=None):
        if patient_id in busy: raise HTTPException(409, "This patient already has a generation task running.")
        job_id = str(uuid4())
        job = {"job_id": job_id, "patient_id": patient_id, "status": "queued", "progress": {"completed": 0, "total": 1, "message": "Waiting to start"},
            "created_at": datetime.now(timezone.utc).isoformat()}
        if run_id is not None:
            job["run_id"] = run_id
        jobs[job_id] = job
        busy.add(patient_id)

        def progress(completed, total, message):
            job["progress"] = {"completed": completed, "total": total, "message": message}

        async def run():
            job["status"] = "running"
            try:
                result = await operation(progress)
                processing = (result or {}).get("processing") or {}
                failed = processing.get("status") in {"failed", "discarded"}
                job.update(status="failed" if failed else "completed", result=result)
                if failed:
                    job["error"] = (result.get("demo_receipt") or {}).get("error") or processing.get("error") or "This update could not be read. The confirmed patient information has been kept. Retry this update."
                    progress(0, 1, job["error"])
                elif processing.get("targets_complete") is False:
                    progress(1, 1, "Some records could not be read. Review the available information, then retry this update.")
                elif processing.get("status") == "no_patient_change":
                    progress(1, 1, "This record was read. It does not change the confirmed patient information.")
                else:
                    progress(1, 1, "The proposed pathway is ready for review")
            except asyncio.CancelledError:
                job.update(status="failed", error="Server stopped before generation finished. Submit the delivery again to reuse completed extractions.")
                raise
            except Exception as exc:
                job.update(status="failed", error=settings.redact(str(exc))[:900])
            finally:
                busy.discard(patient_id)
                job["finished_at"] = datetime.now(timezone.utc).isoformat()

        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        # Keep recent job results bounded; patient views and source histories are persistent.
        finished = [key for key, value in jobs.items() if value["status"] in {"completed", "failed"}]
        for old in finished[:-100]: jobs.pop(old, None)
        return {"job_id": job_id, "patient_id": patient_id, "status": "queued", **({"run_id": run_id} if run_id is not None else {})}

    @app.get("/api/health")
    def health():
        return {"configured": bool(settings.api_key and settings.api_base_url), "model": settings.model, "status": "ok"}

    @app.get("/api/cases")
    def case_list():
        # 医护端只列当前在演示的病例；糖尿病病例已放弃，数据和接口保留但不再出现在选择列表里。
        return {"cases": [case.metadata() for name, case in cases.items() if name not in RETIRED_CASES]}

    @app.get("/api/cases/{case_id}/demo-state")
    def case_demo_state(case_id: str, patient_id: str | None = None):
        case = case_or_404(case_id)
        return build_demo_state(service.store, case, patient_id or case.patient_id, jobs)

    def hospital_change_context(case, patient_id):
        if patient_id != case.patient_id:
            raise HTTPException(409, "Send hospital changes to the original patient pathway.")
        snapshot = service.store.published_snapshot(patient_id)
        view = snapshot.get("view")
        if not view or not snapshot.get("publication_ref"):
            raise HTTPException(409, "Publish the patient pathway before sending a hospital change.")
        return view, service.store.source_history(patient_id)

    @app.get("/api/cases/{case_id}/hospital-changes")
    def hospital_change_options(case_id: str, patient_id: str | None = None):
        case = case_or_404(case_id)
        patient_id = patient_id or case.patient_id
        snapshot = service.store.published_snapshot(patient_id)
        view = snapshot.get("view")
        if patient_id != case.patient_id or not view:
            return {"available": False, "appointments": [], "corrections": [],
                    "message": "Publish the first patient update before sending hospital changes."}
        history = service.store.source_history(patient_id)
        run = resolve_run(service.store, case, patient_id)
        return {"available": True,
                "appointments": hospital_changes.changeable_items(history, view),
                "corrections": hospital_changes.available_corrections(case, history, view),
                "story_now": hospital_changes.story_now(history).isoformat(timespec="minutes"),
                "story_diverged": bool(hospital_changes.external_source_keys(case, run, history))}

    @app.post("/api/cases/{case_id}/hospital-changes", status_code=202)
    async def send_hospital_change(case_id: str, body: HospitalChangeRequest):
        case = case_or_404(case_id)
        patient_id = body.patient_id or case.patient_id
        require_demo_idle(patient_id)
        require_review_finished(patient_id)
        run = resolve_run(service.store, case, patient_id)
        if run and (run.get("_unknown") or run.get("_requires_restart")):
            raise HTTPException(409, "Refresh the current simulation before sending a hospital change.")
        if run and "run_id" in body.model_fields_set and body.run_id != run.get("run_id"):
            raise HTTPException(409, "This demo has changed since this page was loaded. Refresh before sending a change.")
        view, history = hospital_change_context(case, patient_id)
        if body.type == "correction":
            options = {item["correction_key"]: item for item in hospital_changes.available_corrections(case, history, view)}
            if body.correction_key not in options:
                raise HTTPException(409, "This correction no longer applies to the current patient page. Refresh to see the available corrections.")
            source = case.records[body.correction_key]
            label = options[body.correction_key]["title"]
            received_at = max(source.authoredAt, hospital_changes.story_now(history).isoformat(timespec="seconds"),
                              key=lambda value: datetime.fromisoformat(value.replace("Z", "+00:00")))
        else:
            try:
                source = hospital_changes.build_change(body.model_dump(), history, view, case.bindings)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            label = {"reschedule": "Appointment changed", "cancel": "Appointment cancelled",
                     "create": "New appointment booked"}[body.type]
            received_at = source.authoredAt
        try:
            _check_boundary(source.sourcePayload)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        request = hospital_changes.change_request(case, patient_id, source).model_copy(update={"received_at": received_at})
        marker = {"type": body.type, "label": label, "source_key": source.key, "operation": source.operation,
                  "received_at": received_at, "auto_publish": body.auto_publish}

        async def run_change(progress):
            result = await service.ingest(request, progress, review=True)
            processing = result.get("processing") or {}
            proposal = service.store.pending_proposal(patient_id)
            if proposal and (result.get("proposal") or {}).get("proposal_id") == proposal["proposal_id"]:
                proposal_view = dict(proposal["view"], hospital_change=marker)
                service.store.update_proposal_view(patient_id, proposal["proposal_id"], proposal_view)
                ready = processing.get("status") == "reviewable" and processing.get("targets_complete") is not False
                if body.auto_publish and ready:
                    service.store.decide_proposal(patient_id, proposal["proposal_id"], "approved",
                        "Published automatically after a hospital system change.", "Automatic publication")
                    result["auto_published"] = True
                    result["message"] = f"{label}: the patient page was updated automatically."
                else:
                    result["message"] = (f"{label}: a pathway update is ready for review. The patient page has not changed."
                                         if ready else
                                         "The hospital change could not be read completely. The patient page has not changed. Review the available information or retry.")
            elif processing.get("status") == "no_patient_change":
                result["message"] = f"{label}: the record was received but does not change the patient page."
            result["hospital_change"] = marker
            return result

        return start_job(patient_id, run_change)

    @app.get("/api/patient-explanations")
    def patient_explanations(snapshot_id: str | None = None):
        try:
            return load_patient_explanations(snapshot_store=knowledge_drafts.snapshots, snapshot_id=snapshot_id)
        except KeyError:
            raise HTTPException(404, "The requested knowledge version is no longer available.") from None
        except (OSError, ValueError, TypeError):
            raise HTTPException(503, "Patient explanations are temporarily unavailable.") from None

    @app.get("/api/patients")
    def patients():
        return {"patients": [dict(p, name=record_patient_name(p["patient_id"]), review_pending=service.store.publication_state(p["patient_id"])["review_pending"]) for p in service.store.list_patients()]}

    @app.get("/api/patients/{patient_id}/pathway-status")
    def pathway_status(patient_id: str, lang: str | None = None):
        state = service.store.publication_state(patient_id)
        translation = None
        if lang and lang != "en":
            translation = {"language": lang,
                           "ready": state["version"] is None or translation_ready.get((patient_id, lang)) == state["version"],
                           "preparing": (patient_id, lang) in translation_inflight}
        pending = state["review_pending"]
        knowledge_snapshot = load_published_knowledge_snapshot(knowledge_drafts.snapshots)
        return {"patient_id": patient_id, "version": state["version"],
                "publication_id": state["publication_id"],
                "review_kind": state["review_kind"],
                "status": "ready" if state["has_published_view"] else "updating" if patient_id in busy else "awaiting_review" if pending else "empty",
                "review_pending": pending, "update_status": "under_review" if pending else "current",
                "presentation_version": PRESENTATION_VERSION,
                "contact_request_version": service.store.contact_request_version(patient_id),
                "patient_explanations_version": patient_explanations_version(knowledge_drafts.snapshots),
                "knowledge_version": knowledge_snapshot["snapshot_id"],
                "translation": translation}

    @app.get("/api/patients/{patient_id}/language")
    def patient_language(patient_id: str):
        return {"language": service.store.patient_language(patient_id)}

    @app.put("/api/patients/{patient_id}/language")
    async def save_patient_language(patient_id: str, body: PatientLanguage):
        """把界面语言记在患者账号上；不是英文时立即在后台准备这位患者已发布内容的译文。
        （必须在事件循环里运行，才能启动后台翻译任务。）"""
        from .content_translation import LANGUAGES
        if body.language != "en" and body.language not in LANGUAGES:
            raise HTTPException(422, "Unsupported language")
        service.store.set_patient_language(patient_id, body.language)
        if body.language != "en":
            schedule_publication_translation(patient_id, body.language)
        return {"language": body.language}

    @app.get("/api/patients/{patient_id}/pathway")
    def pathway(patient_id: str, audience: Literal["patient", "clinician"] | None = None):
        published_snapshot = service.store.published_snapshot(patient_id)
        view = published_snapshot["view"]
        if view is None:
            pending = service.store.publication_state(patient_id)["review_pending"]
            status = "updating" if patient_id in busy else "awaiting_review" if pending else "empty"
            return {"status": status, "patient_id": patient_id,
                "version": None, "publication_ref": None, "tracks": [], "next_actions": [], "issues": [],
                "patient_summary": None, "review_pending": bool(pending), "update_status": "under_review" if pending else None}
        knowledge_snapshot = load_published_knowledge_snapshot(knowledge_drafts.snapshots)
        source_history = service.store.source_history(patient_id)
        approved_edits = service.store.approved_proposal_edits(patient_id)
        from .result_availability import VERSION as RESULT_AVAILABILITY_VERSION
        from .source_coverage import RELATION_EVIDENCE_VERSION, manifest_digest
        from .patient_events import EVENT_BUILDER_VERSION
        relation_facts = service.store.approved_relation_facts(patient_id, view)
        relation_digest = manifest_digest({"facts": [fact.model_dump(mode="json") for fact in relation_facts]})
        display_key = display_input_key(patient_id, view, published_snapshot["publication_ref"],
            source_history, knowledge_snapshot, approved_edits,
            projection_version=PROJECTION_VERSION, presentation_version=PRESENTATION_VERSION,
            rule_versions=(RESULT_AVAILABILITY_VERSION, RELATION_EVIDENCE_VERSION,
                           EVENT_BUILDER_VERSION, relation_digest))

        def rebuild_display():
            view = published_snapshot["view"]
            coverage, published_history = service.publication_reads.read(view, source_history,
                publication_ref=published_snapshot["publication_ref"],
                history_loader=lambda: service.store.iter_published_evidence(patient_id, lazy=True),
                relation_facts=relation_facts)
            # A projection-rule update may predate the currently stored published
            # snapshot. Rebuild from that snapshot only, in memory, so a corrected
            # grouping can be displayed without publishing a fake medical update.
            projection_rebuilt = False
            if view.get("summary", {}).get("projection_version") != PROJECTION_VERSION:
                rebuilt = _reproject_published_view(
                    patient_id, view, service.store, knowledge_snapshot, coverage=coverage,
                    historical_evidence=published_history, approved_edits=approved_edits)
                if rebuilt is not None:
                    view = rebuilt
                    projection_rebuilt = True
            if coverage.complete:
                refreshed_content = refresh_published_fulfillment_relations(view, coverage.current_sources)
                if refreshed_content is not None:
                    view = refreshed_content
            # Knowledge changes update derived explanations on read. The saved
            # clinical projection and its review/version history remain untouched.
            knowledge_changed = (view.get("summary", {}).get("knowledge_snapshot_id")
                                 != knowledge_snapshot["snapshot_id"])
            if knowledge_changed:
                context = legacy_knowledge_context(view)
                for track in view.get("tracks", []):
                    for activity in track.get("activities", []):
                        activity["knowledge"] = rematch_legacy_knowledge(activity, context, knowledge_snapshot)
            # Existing saved views can outlive a presentation-rule update. Refresh
            # derived patient groupings when either their contract or knowledge
            # snapshot changes, without changing the stored medical history.
            saved_documents = view.get("source_documents") or {}
            # 收到或被引用不代表读懂并发布。当前解释只从准确准入来源重建，
            # 旧报告原文留在专用历史，不能把失败来源的正文或关系带回当前。
            current_keys = {row["key"] for row in coverage.current_sources}
            refreshed_documents = (source_document_metadata([], current_keys, coverage=coverage)
                                   if coverage.complete else {})
            from .scheduling_responsibility import (missing_scheduling_references,
                published_scheduling_references, retain_scheduling_references)
            if missing_scheduling_references(refreshed_documents):
                safe_reference_view = {**view, "source_documents": refreshed_documents}
                references = published_scheduling_references(safe_reference_view, published_history)
                retain_scheduling_references(refreshed_documents, references, view.get("as_of"))
            metadata_changed = saved_documents != refreshed_documents
            if (projection_rebuilt
                    or view.get("summary", {}).get("presentation_version") != PRESENTATION_VERSION
                    or knowledge_changed or metadata_changed):
                # 先收集快照已有的报告历史，再把其原文限制为准确已发布版本。
                view["report_history"] = retained_report_versions(view)
                view["source_documents"] = refreshed_documents
                historical_sources = [SourceEnvelope.model_validate({key: value for key, value in source.items()
                                        if key in SourceEnvelope.model_fields}) for source in coverage.historical_sources]
                historical_documents = source_document_metadata(historical_sources,
                    {row.key for row in historical_sources})
                for entry in view["report_history"]:
                    entry["source_documents"] = {}
                    for key in entry.get("source_keys", []):
                        metadata = historical_documents.get(key)
                        if (metadata and metadata.get("source_identity") == entry.get("identity")
                                and (not entry.get("revision") or metadata.get("source_revision") == entry["revision"])):
                            entry["source_documents"][key] = metadata
                            if not entry.get("revision"):
                                entry["revision"] = metadata.get("source_revision")
                view["report_history"] = retained_report_versions(view)
                operations = {source["key"]: source["operation"] for source in coverage.current_sources}
                for track in view.get("tracks", []):
                    for activity in track.get("activities", []):
                        activity["source_operations"] = {
                            key: operations[key]
                            for key in activity.get("source_keys", [])
                            if key in operations
                        }
                retain_overrides(view, approved_overrides(view, service.store, patient_id, edits=approved_edits))
                view = add_care_steps(view, knowledge_snapshot)
                view.setdefault("summary", {})["knowledge_snapshot_id"] = knowledge_snapshot["snapshot_id"]
            return view, coverage.complete

        view = published_display_cache.read(display_key, rebuild_display)
        view["status"] = "partial" if any(i["code"] == "extraction_failed" for i in view["issues"]) else "ready"
        if patient_id in {case.patient_id for case in cases.values()}:
            view["patient_name"] = record_patient_name(patient_id)
        publication_state = service.store.publication_state(patient_id)
        # 读取期间可能已发布另一版。当前响应仍标明它自己的准确发布，
        # 不能把较新的发布编号贴到较旧内容上；状态轮询会触发下一次读取。
        view["publication_id"] = (published_snapshot["publication_ref"] or {}).get("publication_id")
        view["publication_ref"] = published_snapshot["publication_ref"]
        view["review_pending"] = publication_state["review_pending"]
        view["review_kind"] = publication_state["review_kind"]
        view["update_status"] = "under_review" if view["review_pending"] else "current"
        case = next((c for c in cases.values() if c.patient_id == patient_id), None)
        if case:
            keys = {s["key"] for s in service.store.source_history(patient_id)}
            baseline = (case.source_deliveries(case.baseline)
                        if view.get("demo_context", {}).get("queue_version") == SOURCE_QUEUE_VERSION else case.baseline)
            view["delivery_progress"] = {"completed": sum(set(d["recordKeys"]).issubset(keys) for d in baseline), "total": len(baseline)}
        if audience == "patient":
            # Audit snapshots remain in storage and in the clinician response.
            # Patient details keep current facts, sources, reports and steps.
            return JSONResponse(_patient_view_copy(view))
        return view

    @app.get("/api/patients/{patient_id}/playback")
    def playback_manifest(patient_id: str, mode: str = "published"):
        """Read-only manifest of published or reconstructed source playback."""
        if mode not in {"published", "source"}:
            raise HTTPException(400, "Playback mode must be published or source.")
        history = list(service.store.iter_published_history(patient_id))
        if not history:
            raise HTTPException(404, "No published care pathway versions are available for this patient.")
        if mode == "source":
            published = history[-1]["view"]
            case = next((item for item in cases.values() if item.patient_id == patient_id), None)
            steps = source_playback_steps(case, published, service.store.source_history(patient_id))
            if not steps:
                raise HTTPException(404, "No received source records are available for source playback.")
            return {
                "playback_id": source_playback_id(patient_id, published),
                "patient_id": patient_id,
                "kind": "source",
                "label": "Source record playback",
                "total": len(steps),
                "steps": steps,
            }
        playback_id = _playback_id(patient_id, "published")
        return {
            "playback_id": playback_id,
            "patient_id": patient_id,
            "kind": "published",
            "label": "Published version playback",
            "total": len(history),
            "steps": [
                {
                    "step": index,
                    "snapshot_id": item["id"],
                    "source_revision": item["revision"],
                    "proposal_id": item["proposal_id"],
                    "published_at": item["published_at"],
                    "playback_status": "published",
                }
                for index, item in enumerate(history)
            ],
        }

    @app.get("/api/patients/{patient_id}/playback/{step}")
    def playback_step(patient_id: str, step: int, playback_id: str | None = None, mode: str = "published",
                      lang: str | None = None):
        """Read one published snapshot for manual patient-facing review.

        This endpoint deliberately never rebuilds, publishes, resets, or calls a
        model. The returned pathway is a detached patient-safe copy of the
        stored publication snapshot.
        """
        if mode not in {"published", "source"}:
            raise HTTPException(400, "Playback mode must be published or source.")
        history = list(service.store.iter_published_history(patient_id))
        if not history:
            raise HTTPException(404, "No published care pathway versions are available for this patient.")
        case = next((item for item in cases.values() if item.patient_id == patient_id), None)
        expected = (_playback_id(patient_id, "published") if mode == "published"
                    else source_playback_id(patient_id, history[-1]["view"]))
        if playback_id is not None and playback_id != expected:
            raise HTTPException(409, "This playback link belongs to a different patient or mode.")
        if mode == "source":
            published = history[-1]["view"]
            steps = source_playback_steps(case, published, service.store.source_history(patient_id))
            if step < 0 or step >= len(steps):
                raise HTTPException(404, "This source playback step does not exist.")
            try:
                pathway = build_source_playback_view(patient_id, published, service.store.source_history(patient_id), steps,
                                                     step, load_published_knowledge_snapshot(),
                                                     relation_facts=service.store.approved_relation_facts(patient_id, published),
                                                     earlier_views=[item["view"] for item in history])
            except (IndexError, KeyError, TypeError, ValueError) as exc:
                raise HTTPException(409, "This source playback cannot be reconstructed safely. The published pathway is unchanged.") from exc
            # 正式发布时会和上一版比较同一预约的计划时间（改期框的“原来时间”）；回看逐步重建，
            # 这里同样和上一步比较，改期那一步才显示“New time / Previously”。
            if step > 0:
                try:
                    from .patient_content import schedule_changes
                    previous = build_source_playback_view(patient_id, published, service.store.source_history(patient_id), steps,
                                                          step - 1, load_published_knowledge_snapshot(),
                                                          relation_facts=service.store.approved_relation_facts(patient_id, published),
                                                          earlier_views=[item["view"] for item in history])
                    changes = schedule_changes(previous, pathway)
                    if changes and isinstance(pathway.get("patient_content"), dict):
                        pathway["patient_content"] = {**pathway["patient_content"], "schedule_changes": changes}
                except (IndexError, KeyError, TypeError, ValueError):
                    pass
            pathway = _patient_view_copy(pathway)
            step_meta = steps[step]
            step_meta = {**step_meta, "playback_status": "reconstructed_from_approved_facts"}
        else:
            if step < 0 or step >= len(history):
                raise HTTPException(404, "This playback step does not exist.")
            item = history[step]
            pathway = _patient_view_copy(item["view"])
            step_meta = {
                "snapshot_id": item["id"],
                "source_revision": item["revision"],
                "proposal_id": item["proposal_id"],
                "published_at": item["published_at"],
                "playback_status": "published",
            }
        if patient_id in {case.patient_id for case in cases.values()}:
            pathway["patient_name"] = record_patient_name(patient_id)
        return {
            "playback_id": expected,
            "patient_id": patient_id,
            "kind": mode,
            "step": step,
            "total": len(steps) if mode == "source" else len(history),
            "step_meta": step_meta,
            "pathway": pathway,
            # 回看是只读的，不按需调用模型；这里只取已经译好（预先跑出）的句子，其余照常显示英文。
            **({"translations": playback_translations(patient_id, pathway, lang)} if lang else {}),
        }

    def playback_translation_texts(patient_id: str, pathway: dict) -> list[str]:
        """回看某一步患者能看到的文字：这一步重建的就诊路径（含原始病历），加上和正式页面共用的院区、词条、知识库讲解。"""
        from .content_translation import collect_display_texts, collect_texts
        texts = collect_texts(pathway) + collect_display_texts(pathway)
        display_strings({key: value for key, value in pathway.items() if key != "source_documents"}, texts)
        display_strings(pathway.get("source_documents") or {}, texts)
        # “解释这些词”的词名是页面按词条规则从这一步的病历文字里截出来的（如 “Influenza A virus”）：
        # 正式页面按需补翻，回看不能补翻，所以按同样的规则先找出这些词。
        texts += playback_term_words(texts)
        texts += publication_translation_texts(patient_id) + extended_translation_texts(patient_id)
        # 页面把几条“Contact your health centre if …”合成“Contact your health centre if:”加列表，
        # 列表项是 if 后面那半句（首字母大写）；按同样的规则先备好这些列表项。
        lead = re.compile(r"^Contact (?:your|the) health cent(?:re|er) if (.+)$", re.I)
        texts += [tail[0].upper() + tail[1:] for tail in (m.group(1) for m in map(lead.match, texts) if m)]
        # 页面脚本里写死、界面词表还没收的句子：正式页面按需补翻，回看不能补翻，所以把已译好的一并给出。
        texts += sorted(patient_ui_literals())
        return list(dict.fromkeys(texts))

    term_patterns_holder: dict[str, list] = {}

    def playback_term_words(texts: list[str]) -> list[str]:
        if "patterns" not in term_patterns_holder:
            try:
                terms = list((term_help() or {}).get("terms") or [])
            except Exception:  # 词条读不到时只少了词名译文，页面照常显示英文词名
                return []
            compiled = []
            for term in terms:
                try:
                    compiled.append(re.compile(rf"(?<![\w-])(?:{term['pattern']})(?![\w-])", re.I))
                except (KeyError, re.error):
                    continue
            term_patterns_holder["patterns"] = compiled
        corpus = "\n".join(dict.fromkeys(texts))
        words: list[str] = []
        for pattern in term_patterns_holder["patterns"]:
            words.extend(match.group(0) for match in pattern.finditer(corpus))
        return list(dict.fromkeys(words))

    def playback_translations(patient_id: str, pathway: dict, lang: str) -> dict:
        from .content_translation import LANGUAGES, cached_translations
        if lang not in LANGUAGES:
            return {}
        return cached_translations(service.store, playback_translation_texts(patient_id, pathway), lang,
                                   settings.translation_model)

    @app.get("/api/patients/{patient_id}/sources")
    def sources(patient_id: str): return {"sources": service.store.source_history(patient_id)}

    @app.get("/api/patients/{patient_id}/published-sources")
    def published_sources(patient_id: str):
        snapshot = service.store.published_snapshot(patient_id)
        coverage, _ = service.publication_reads.read(snapshot["view"], service.store.source_history(patient_id),
            publication_ref=snapshot["publication_ref"],
            history_loader=lambda: service.store.iter_published_evidence(patient_id, lazy=True),
            relation_facts=service.store.approved_relation_facts(patient_id, snapshot["view"]))
        return {"sources": coverage.historical_sources}

    @app.get("/api/patients/{patient_id}/notifications")
    def patient_notifications(patient_id: str, unread_only: bool = False, limit: int | None = None):
        """Return notifications, unread count and publication identity from one snapshot."""
        try:
            return service.store.notification_snapshot(patient_id, unread_only=unread_only, limit=limit)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/api/patients/{patient_id}/notifications/unread-count")
    @app.get("/api/patients/{patient_id}/notifications/count")
    def patient_notification_count(patient_id: str):
        return {"unread_count": service.store.unread_notification_count(patient_id, grouped=True)}

    @app.get("/api/patients/{patient_id}/notifications/{notification_id}/activity")
    def patient_notification_activity(patient_id: str, notification_id: str):
        snapshot = service.store.notification_activity_snapshot(patient_id, notification_id)
        if snapshot is None:
            raise HTTPException(404, "This update is not available for this patient.")
        return voice_display_tree(snapshot)

    @app.get("/api/patients/{patient_id}/notifications/{notification_id}/report")
    def patient_notification_report(patient_id: str, notification_id: str):
        """只读查看这条已分享通知当时的报告，不借用当前版或待审来源。"""
        from .report_notifications import resolve_notification_report

        try:
            snapshot = service.store.notification_report_snapshot(patient_id, notification_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None
        if snapshot is None:
            raise HTTPException(404, "This update is not available for this patient.")
        # 当时分享的报告同样用患者口吻显示；原始记录（original/control records）保持原样。
        return voice_display_tree(resolve_notification_report(snapshot))

    @app.post("/api/patients/{patient_id}/notifications/{notification_id}/read")
    @app.patch("/api/patients/{patient_id}/notifications/{notification_id}/read")
    def mark_patient_notification_read(patient_id: str, notification_id: str):
        try:
            notification = service.store.mark_notification_read(patient_id, notification_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None
        return {"notification": notification,
                "unread_count": service.store.unread_notification_count(patient_id, grouped=True)}

    @app.post("/api/patients/{patient_id}/notifications/read-all")
    @app.post("/api/patients/{patient_id}/notifications/mark-all-read")
    def mark_all_patient_notifications_read(patient_id: str):
        updated = service.store.mark_all_notifications_read(patient_id)
        return {"updated": updated, "unread_count": service.store.unread_notification_count(patient_id, grouped=True)}

    @app.get("/api/provider-sites")
    def provider_sites():
        """虚构机构目录中的院区（地址、入口、服务点、楼层图），按来源系统编号索引；只读、不含患者资料。"""
        directory_path = Path(__file__).resolve().parents[1] / "data" / "synthetic" / "lifecycle" / "provider-directory.json"
        try:
            directory = json.loads(directory_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"sites_by_system": {}}
        organizations = {item.get("organizationId"): item for item in directory.get("organizations", [])}
        sites = {}
        for system in directory.get("systems", []):
            organization = organizations.get(system.get("organizationId")) or {}
            if organization.get("sites"):
                sites[system.get("systemId")] = {"organization_name": organization.get("name"), "sites": organization["sites"]}
        return {"sites_by_system": sites}

    @app.get("/api/health-centre-contacts")
    def health_centre_contacts():
        """联系页的公共卫生站联系目录（按城市；照设计稿录入，号码经设计师核实）；只读、不含患者资料。"""
        path = Path(__file__).resolve().parents[1] / "data" / "synthetic" / "health-centre-contacts.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"cities": []}
        return {"cities": data.get("cities") or []}

    @app.get("/api/typical-pathways")
    def typical_pathways():
        """维护中的一般就医流程（一般知识，非个人计划）。“可能的下一步”由后台在步骤列表里算好；这里供翻译预先收集步骤名。"""
        path = Path(__file__).resolve().parents[1] / "data" / "knowledge" / "typical-pathways-v1.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"pathways": []}

    @app.get("/api/term-help")
    def term_help():
        """页面“解释这些词”用的词条：维护中的患者词汇加补充词条，每条带公开来源；一般解释，不是个人医疗建议。"""
        knowledge = Path(__file__).resolve().parents[1] / "data" / "knowledge"
        terms = []
        for name in ("patient-language-v1.json", "patient-term-help-v1.json"):
            try:
                catalog = json.loads((knowledge / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            sources = {item["sourceId"]: item for item in catalog.get("sources", [])}
            for entry in catalog.get("terms", []):
                source = sources.get(entry.get("sourceId"))
                if not source or not entry.get("explanation"):
                    continue
                terms.append({"term_id": entry["termId"], "pattern": entry["pattern"],
                              "context_pattern": entry.get("contextPattern"), "explanation": entry["explanation"],
                              "source": {"title": source.get("title"), "publisher": source.get("publisher"),
                                         "url": source.get("url")}})
        return {"terms": terms}

    def published_patient_view(patient_id: str) -> dict:
        """与患者页完全相同的已发布内容（内容接口返回的是打包好的响应，这里解开成数据）。"""
        response = pathway(patient_id, "patient")
        return json.loads(response.body) if hasattr(response, "body") else response

    @app.get("/api/patients/{patient_id}/translations")
    def patient_translations(patient_id: str, lang: str):
        """已发布内容的译文（只读缓存，不调用模型）：只返回通过数字、否定和不确定说法检查的句子。"""
        from .content_translation import LANGUAGES, cached_translations, collect_texts
        if lang not in LANGUAGES:
            return {"language": lang, "translations": {}}
        # 首屏内容加点开才看到的内容（原始病历、院区路线、词条、知识库讲解）：已译好的一次给齐，
        # 页面打开详情时不用先显示英文再去补翻。
        texts = list(dict.fromkeys(publication_translation_texts(patient_id) + extended_translation_texts(patient_id)))
        return {"language": lang, "translations": cached_translations(service.store, texts, lang, settings.translation_model),
                "sentences": len(texts)}

    visible_strings_memo: dict[str, tuple] = {}

    def patient_visible_strings(patient_id: str) -> set[str]:
        """患者能看到的全部文字（就诊路径、通知、消息、原始病历、院区路线、词条、知识库讲解，以及患者页脚本里固定的界面文字），用来核对页面送来的句子确实出自这些内容。"""
        # 同一版发布和同一批通知下内容不变，记住结果，页面连续补翻时不用每次重读全部记录。
        marker = content_marker(patient_id)
        if marker is not None and visible_strings_memo.get(patient_id, (None,))[0] == marker:
            return visible_strings_memo[patient_id][1]
        strings: set[str] = set()

        def walk(value):
            if isinstance(value, str):
                if re.search(r"[A-Za-z]", value):
                    strings.add(value.strip())
            elif isinstance(value, dict):
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
        walk(published_patient_view(patient_id))
        strings.update(extended_translation_texts(patient_id))
        strings.update(patient_ui_literals())
        # “了解”页显示的是已发布的知识库讲解（所有患者共用），同样允许按需翻译。
        # 联系页的卫生站目录（开放时间、分线电话的说明）也是患者看得到的文字；卫生站正式名称页面不送来翻译。
        for loader in (lambda: patient_notifications(patient_id), lambda: patient_contacts(patient_id),
                       health_centre_contacts,
                       lambda: load_patient_explanations(snapshot_store=knowledge_drafts.snapshots)):
            try:
                result = loader()
                walk(json.loads(result.body) if hasattr(result, "body") else result)
            except Exception:  # 通知或消息暂时读不到时，只用就诊路径核对
                continue
        if marker is not None:
            visible_strings_memo[patient_id] = (marker, strings)
        return strings

    @app.post("/api/patients/{patient_id}/translations/on-demand")
    async def translate_visible_content(patient_id: str, body: OnDemandTranslation):
        """翻译页面上实际显示、但还没有译文的病历内容句子（会调用模型）。
        只接受出自该患者已发布内容的句子；译文照样过数字、否定、不确定说法和回译检查。"""
        from .content_translation import LANGUAGES, cached_translations, translate_missing
        if body.lang not in LANGUAGES:
            raise HTTPException(422, "Unsupported language")
        visible = patient_visible_strings(patient_id)
        corpus = "\n".join(visible)
        # 页面会把记录类型名里的连字符、下划线换成空格（“respiratory-virus” → “respiratory virus”），按同样方式比较。
        loose = lambda value: re.sub(r"[\s_-]+", " ", value).casefold()
        loose_corpus = loose(corpus)
        texts = []
        for text in dict.fromkeys(item.strip() for item in body.texts):
            if 2 <= len(text) <= 1500 and re.search(r"[A-Za-z]", text) and (
                    text in visible or text in corpus or loose(text) in loose_corpus):
                texts.append(text)
        if texts:
            try:
                await translate_missing(service.store, settings, texts, body.lang, patient_id)
            except RuntimeError as exc:
                raise HTTPException(503, str(exc)) from None
            except (openai.APIError, asyncio.TimeoutError):
                # 模型服务暂时不可用（502/503、超时）：已有的译文照常返回，没译成的句子放进 retry_later，
                # 页面过一会儿再请求。以前这里会变成 500 错误，页面拿不到任何译文。
                pass
        translations = cached_translations(service.store, texts, body.lang, settings.translation_model)
        # 没有缓存记录的句子是这次模型调用失败（超时、服务忙）：页面过一会儿可以再请求。
        # 检查没通过的、不属于这位患者内容的句子不在这里，页面不必重试，按设计显示英文。
        from .content_translation import cache_key as translation_key
        retry_later = [text for text in texts if text not in translations
                       and service.store.get_cached(translation_key(text, body.lang, settings.translation_model)) is None]
        return {"language": body.lang, "accepted": len(texts), "rejected": len(body.texts) - len(texts),
                "translations": translations, "retry_later": retry_later}

    @app.post("/api/patients/{patient_id}/translations")
    async def prepare_patient_translations(patient_id: str, lang: str):
        """翻译已发布内容里还没有译文的句子（会调用模型）；未通过检查的句子页面上继续显示英文。"""
        from .content_translation import LANGUAGES, collect_texts, translate_missing
        if lang not in LANGUAGES:
            raise HTTPException(422, "Unsupported language")
        texts = collect_texts(published_patient_view(patient_id))
        try:
            return await translate_missing(service.store, settings, texts, lang, patient_id)
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None

    def assistant_view_and_contacts(patient_id: str, playback: AssistantPlayback | None) -> tuple[dict, dict | None]:
        """助手依据的内容：正式页面用当前已发布内容；回看时用这一步重建的内容（和回看页面显示的同一份），
        “今天”和联系方式也按这一步，不能拿后面才收到的结果回答前面的步骤。"""
        if playback is None:
            try:
                contacts = patient_contacts(patient_id)
            except Exception:  # 联系方式读不到时助手照常回答，只是不能引用电话和服务时间
                contacts = None
            return published_patient_view(patient_id), contacts
        view = playback_step(patient_id, playback.step, playback.playback_id, playback.mode)["pathway"]
        try:
            contacts = {**published_contacts(view, service.store.source_history(patient_id)), "requests": []}
        except Exception:
            contacts = None
        return view, contacts

    @app.post("/api/patients/{patient_id}/assistant")
    async def patient_assistant(patient_id: str, body: AssistantRequest):
        """智能助手：只依据患者能看到的已发布内容回答；危险信号固定回复；聊天内容不存储。"""
        from .assistant import answer as assistant_answer
        view, contacts = assistant_view_and_contacts(patient_id, body.playback)
        try:
            return await assistant_answer(settings, view,
                                          [item.model_dump() for item in body.messages], body.lang,
                                          store=service.store, patient_id=patient_id, contacts=contacts,
                                          context=body.context.model_dump() if body.context else None)
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None
        except openai.APIError:  # 模型服务暂时不可用或超时：告诉页面“稍后再试”，不报内部错误
            raise HTTPException(503, "model_unavailable") from None

    @app.post("/api/patients/{patient_id}/assistant/stream")
    async def patient_assistant_stream(patient_id: str, body: AssistantRequest):
        """同上，但边生成边送出（每行一个 JSON 事件）：thinking → kind → draft（未核对的文字，逐渐变长）→ final（核对后的结果）。"""
        from .assistant import answer_stream
        view, contacts = assistant_view_and_contacts(patient_id, body.playback)

        async def events():
            try:
                async for event in answer_stream(settings, view, [item.model_dump() for item in body.messages], body.lang,
                                                 store=service.store, patient_id=patient_id, contacts=contacts,
                                                 context=body.context.model_dump() if body.context else None):
                    yield json.dumps(event, ensure_ascii=False) + "\n"
            except (RuntimeError, openai.APIError):  # 模型服务暂时不可用：页面显示“稍后再试”
                yield json.dumps({"type": "error", "error": "model_unavailable"}) + "\n"

        return StreamingResponse(events(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/patients/{patient_id}/assistant/feedback")
    async def send_assistant_feedback(patient_id: str, body: AssistantFeedback):
        """患者确认（可修改）助手起草的消息后发给医护：译成芬兰语、附患者原话，走护士回电请求。"""
        from .assistant import care_team_message_text, translate_for_care_team
        text = body.message.strip()
        if not text:
            raise HTTPException(422, "Message is empty")
        contacts = patient_contacts(patient_id)
        routes = contacts.get("routes") or []
        if not routes:
            raise HTTPException(409, "No contact route has been shared for this patient.")
        try:
            translation = await translate_for_care_team(settings, text)
        except RuntimeError:
            translation = {"finnish": "", "source_language": "", "checked": False}
        message = care_team_message_text(text, translation)
        try:
            snapshot = service.store.published_snapshot(patient_id)
            route = validate_contact_request(snapshot["view"], service.store.source_history(patient_id),
                                             routes[0]["route_id"], None, publication_ref=snapshot["publication_ref"])
            result = service.store.create_contact_request(patient_id, route, None, message)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {**result, "finnish": translation.get("finnish") or "", "translation_checked": translation.get("checked", False),
                "service_name": route.get("service_name")}

    @app.get("/api/patients/{patient_id}/assistant/suggestions")
    def assistant_suggestions(patient_id: str, step: int | None = None, mode: str = "source",
                              playback_id: str | None = None):
        """按患者自己的病历给出推荐问题（英文原句，页面按界面语言显示）；回看时按这一步的内容。"""
        from .assistant import suggested_questions
        try:
            terms = term_help()["terms"]
        except Exception:
            terms = []
        playback = None
        if step is not None:
            if mode not in {"published", "source"}:
                raise HTTPException(400, "Playback mode must be published or source.")
            playback = AssistantPlayback(mode=mode, step=step, playback_id=playback_id)
        view, _ = assistant_view_and_contacts(patient_id, playback)
        return {"suggestions": suggested_questions(view, terms)}

    @app.get("/api/patients/{patient_id}/contacts")
    def patient_contacts(patient_id: str):
        snapshot = service.store.published_snapshot(patient_id)
        view = snapshot["view"]
        sources = service.store.source_history(patient_id)
        return {
            **published_contacts(view, sources, publication_ref=snapshot["publication_ref"]),
            "requests": service.store.contact_requests(patient_id),
        }

    @app.post("/api/patients/{patient_id}/contacts")
    def request_patient_contact(patient_id: str, body: ContactRequest):
        try:
            snapshot = service.store.published_snapshot(patient_id)
            route = validate_contact_request(snapshot["view"], service.store.source_history(patient_id),
                body.route_id, body.activity_id, report_id=body.report_id, report_revision=body.report_revision,
                medication_gap_id=body.medication_gap_id, medication_gap_revision=body.medication_gap_revision,
                publication_ref=snapshot["publication_ref"])
            return service.store.create_contact_request(patient_id, route, body.activity_id, body.message.strip())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/patients/{patient_id}/contacts/{request_id}/withdraw")
    def withdraw_patient_contact(patient_id: str, request_id: str):
        """患者撤回还没处理的回电请求；医护端显示“患者已撤回”。"""
        try:
            return {"request": service.store.withdraw_contact_request(patient_id, request_id)}
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None

    @app.post("/api/patients/{patient_id}/contacts/{request_id}/complete")
    def complete_patient_contact(patient_id: str, request_id: str):
        try:
            return {"request": service.store.complete_contact_request(patient_id, request_id)}
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None

    @app.get("/api/patients/{patient_id}/history")
    def history(patient_id: str): return {"versions": service.store.view_history(patient_id)}

    @app.get("/api/patients/{patient_id}/changes")
    def changes(patient_id: str):
        view = service.store.published_view(patient_id)
        if view is None:
            view = (service.store.pending_proposal(patient_id) or {}).get("view")
        return {"version": view["version"] if view else None, "changes": view["changes"] if view else {"added": [], "updated": [], "removed": []}}

    @app.get("/api/patients/{patient_id}/review")
    def review(patient_id: str):
        proposal = service.store.pending_proposal(patient_id)
        current = service.store.published_view(patient_id)
        if not proposal:
            return {"status": "none", "patient_id": patient_id, "current": current, "proposal": None,
                    "patient_content_candidate": None,
                    "changes": {"added": [], "updated": [], "removed": []}, "change_details": [],
                    "source_keys": [], "source_records": [], "publication_source_keys": [], "publication_source_records": []}
        proposed = proposal["view"]
        update = proposed.get("last_update", {})
        publication = update.get("patient_delta", update)
        source_keys = list(dict.fromkeys(update.get("source_keys", [])))
        publication_keys = list(dict.fromkeys(publication.get("source_keys", source_keys)))
        attempt_id = (proposed.get("source_state", {}).get("manifest") or {}).get("attempt_id")
        processing = service.store.processing_attempt(patient_id, attempt_id) if attempt_id else None
        if processing:
            # 本次收到的来源与相对已发布内容的全部变化分别呈现。
            # 上一次未发布的事实仍可一起审核，但不能冒称这次也重新收到了。
            source_keys = list(dict.fromkeys(ref["source_key"] for ref in processing.get("target_refs", [])))
        source_history = service.store.source_history(patient_id)
        return {"status": proposal["status"], "patient_id": patient_id,
                "current": current, "proposed": proposed,
                "patient_content_candidate": proposed.get("patient_content_candidate"),
                "proposal": {key: proposal[key] for key in ("proposal_id", "source_revision", "base_published_revision", "status", "created_at")},
                "changes": publication.get("changes", proposed.get("changes", {"added": [], "updated": [], "removed": []})),
                "change_details": publication.get("change_details", []), "source_keys": source_keys,
                "source_records": [source for source in source_history if source["key"] in source_keys],
                "publication_source_keys": publication_keys,
                "publication_source_records": [source for source in source_history if source["key"] in publication_keys],
                "edits": service.store.proposal_edits(patient_id, proposal["proposal_id"])}

    @app.get("/api/patients/{patient_id}/review/history")
    def review_history(patient_id: str):
        return {"proposals": service.store.proposal_history(patient_id), "published_versions": service.store.published_history(patient_id), "edits": service.store.proposal_edits(patient_id)}

    @app.get("/api/patients/{patient_id}/review/preview")
    def review_preview(patient_id: str, proposal_id: str, expected_edits: int | None = None):
        try:
            snapshot = service.store.review_preview_snapshot(patient_id, proposal_id)
            if expected_edits is not None and snapshot["edit_count"] != expected_edits:
                raise ValueError("The saved proposal wording has changed. Refresh the review to preview it.")
            proposed = snapshot.pop("view")
            # 预览通过同一来源核验及展示组件，只读整理，不进行发布或模型调用。
            from .source_coverage import publication_ref
            reference = publication_ref(proposed, publication_id=proposal_id, source_revision=snapshot["source_revision"])
            history = service.store.source_history(patient_id)
            coverage, _ = service.publication_reads.read(proposed, history, publication_ref=reference,
                history_loader=lambda: service.store.iter_published_evidence(patient_id, lazy=True))
            if not coverage.complete:
                raise ValueError("This proposal's source coverage could not be verified. Refresh the review before previewing or publishing.")
            contacts = published_contacts(proposed, history, publication_ref=reference)
            proposed = add_care_steps(deepcopy(proposed), load_published_knowledge_snapshot(knowledge_drafts.snapshots))
            candidate = proposed.get("patient_content_candidate")
            if candidate:
                from .patient_content_integration import approve_patient_content_candidate
                state = proposed.get("source_state") or {}
                manifest = state.get("manifest")
                content = approve_patient_content_candidate(
                    candidate,
                    publication_base=state.get("publication_base"),
                    source_manifest_digest=manifest_digest(manifest) if isinstance(manifest, dict) else None,
                )
                if content is not None:
                    proposed["patient_content"] = content
            proposed.pop("patient_content_candidate", None)
            proposed = _patient_view_copy(proposed)
            proposed["patient_name"] = record_patient_name(patient_id)
            proposed["review_pending"] = False
            proposed["update_status"] = "preview"
            return JSONResponse({**snapshot, "pathway": proposed, "sources": coverage.historical_sources,
                                 "contacts": {**contacts, "requests": []}, "preview": True},
                                headers={"Cache-Control": "no-store"})
        except ValueError as exc:
            raise HTTPException(409, str(exc), headers={"Cache-Control": "no-store"}) from None

    @app.post("/api/patients/{patient_id}/scope-review", status_code=202)
    async def prepare_scope_review(patient_id: str):
        if service.store.pending_proposal(patient_id):
            raise HTTPException(409, "Review the waiting update before checking instruction context.")
        published = service.store.published_view(patient_id)
        if not published:
            raise HTTPException(409, "Publish a pathway before checking instruction context.")
        if service.store.revision(patient_id) != published.get("version"):
            raise HTTPException(409, "Review the newly received records first. The confirmed pathway is unchanged.")
        return start_job(patient_id, lambda progress: service.refresh_instruction_context(patient_id, progress))

    @app.post("/api/patients/{patient_id}/wording-review", status_code=202)
    async def prepare_wording_review(patient_id: str):
        if service.store.pending_proposal(patient_id):
            raise HTTPException(409, "Review the waiting update before simplifying existing wording.")
        if not service.store.published_view(patient_id):
            raise HTTPException(409, "Publish a pathway before simplifying its wording.")
        return start_job(patient_id, lambda progress: service.refresh_patient_wording(patient_id, progress))

    @app.post("/api/patients/{patient_id}/review/confirm")
    def confirm_review(patient_id: str, body: ReviewDecision):
        try:
            result = service.store.decide_proposal(patient_id, body.proposal_id, "approved", body.note, body.reviewer, expected_edit_count=body.expected_edit_count)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"status": "approved", "patient_id": patient_id, "proposal_id": body.proposal_id,
                "pathway": service.store.published_view(patient_id), "decision": result}

    @app.post("/api/patients/{patient_id}/review/reject")
    def reject_review(patient_id: str, body: ReviewDecision):
        try:
            result = service.store.decide_proposal(patient_id, body.proposal_id, "rejected", body.note, body.reviewer, expected_edit_count=body.expected_edit_count)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"status": "rejected", "patient_id": patient_id, "proposal_id": body.proposal_id,
                "pathway": service.store.published_view(patient_id), "decision": result}

    @app.post("/api/patients/{patient_id}/review/edit")
    @app.patch("/api/patients/{patient_id}/review/edit")
    def edit_review(patient_id: str, body: ReviewEdit):
        combined = body.title is not None or body.patient_explanation is not None
        if combined:
            if (body.field is not None or body.value is not None
                    or any(value is None for value in (body.title, body.patient_explanation, body.expected_title, body.expected_patient_explanation))):
                raise HTTPException(422, "Save both wording fields and their original saved values together.")
        elif body.field not in {"title", "patient_explanation"} or body.value is None:
            raise HTTPException(422, "Only the patient-facing title or explanation can be edited in this prototype.")
        try:
            result = (service.store.edit_activity_wording(patient_id, body.proposal_id, body.activity_id,
                        body.title, body.patient_explanation, body.expected_title, body.expected_patient_explanation,
                        body.note or "", body.reviewer, event_id=body.event_id,
                        expected_copy_revision=body.expected_copy_revision) if combined else
                      service.store.edit_activity_field(patient_id, body.proposal_id, body.activity_id, body.field, body.value, body.note or "", body.reviewer))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"status": "pending", "patient_id": patient_id, "proposal_id": body.proposal_id,
                "edit": {key: value for key, value in result.items() if key != "view"},
                "review": review(patient_id)}

    @app.post("/api/ingest", status_code=202)
    async def ingest(request: IngestRequest):
        try:
            for source in request.records: _check_boundary(source.sourcePayload)
        except ValueError as exc: raise HTTPException(422, str(exc)) from None
        try:
            require_baseline_context(request.patient_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return start_job(request.patient_id, lambda progress: service.ingest(request, progress, review=True))

    def require_demo_idle(patient_id):
        if patient_id in busy:
            raise HTTPException(409, "Wait for this patient's current update to finish.")

    def checked_demo_run(case, patient_id, body):
        if (body.catalog_signature is not None
                and body.catalog_signature != case.scenario_catalog()["signature"]):
            raise HTTPException(409, "The demo options have changed. Refresh and review the latest source-record counts before continuing.")
        run = resolve_run(service.store, case, patient_id)
        if "run_id" in body.model_fields_set and body.run_id != (run or {}).get("run_id"):
            raise HTTPException(409, "This demo has changed since this page was loaded. Refresh its current status before continuing.")
        return run

    def persist_recovered_run(run):
        existing = service.store.demo_run(run["patient_id"])
        if existing:
            if existing["run_id"] != run["run_id"]:
                raise HTTPException(409, "This demo changed before the update could start. Refresh its current status.")
            if run.get("_reconciled_step") is not None:
                if not service.store.finish_demo_step(run["patient_id"], run["run_id"], run["_reconciled_step"],
                        error=run.get("error"), attempt_id=existing.get("inflight_attempt_id")):
                    raise HTTPException(409, "This demo changed before the recovered update could continue. Refresh its current status.")
        elif not service.store.save_demo_run(run):
            raise HTTPException(409, "This demo changed before the update could start. Refresh its current status.")
        return service.store.demo_run(run["patient_id"])

    def replace_demo_run(case, patient_id, mode, scenario_id=None, *, index=0, clear_patient=False):
        previous = service.store.demo_run(patient_id)
        run = new_run(case, patient_id, mode, scenario_id, index=index)
        if clear_patient:
            # Save replay intent with the new identity, before any job can
            # start. A restart must not lose the instruction to clear history.
            run["phase"] = "clearing"
        if not service.store.save_demo_run(run, expected_run_id=(previous or {}).get("run_id")):
            raise HTTPException(409, "This demo changed before it could start. Refresh its current status.")
        return run

    def receive_demo_step(case, patient_id, run, index):
        deliveries = deliveries_for_run(case, run)
        if not 0 <= index < len(deliveries):
            raise HTTPException(409, "All updates in this demo have arrived. Choose Start over explicitly to replay it.")
        run_id = run["run_id"]
        attempt_id = str(uuid4())
        if not service.store.start_demo_step(patient_id, run_id, index, attempt_id=attempt_id,
                expected_inflight_attempt_id=run.get("inflight_attempt_id")):
            raise HTTPException(409, "This demo changed before the update could start.")

        async def run_step(progress):
            try:
                async with service.lock(patient_id):
                    current = service.store.demo_run(patient_id)
                    if (not current or current["run_id"] != run_id
                            or current.get("inflight_delivery_index") != index
                            or current.get("inflight_attempt_id") != attempt_id):
                        raise ValueError("This demo was replaced before the update could start.")
                    if current["phase"] == "clearing":
                        service.store.reset_patient(patient_id, preserve_demo_run=True)
                        # Repeating a clear after interruption is safe. Mark
                        # it complete only after clearing and before ingest.
                        if not service.store.mark_demo_cleared(patient_id, run_id, index, attempt_id=attempt_id):
                            raise ValueError("This demo changed before its earlier history was cleared.")
                current = service.store.demo_run(patient_id) or {}
                if (current.get("run_id") != run_id or current.get("inflight_delivery_index") != index
                        or current.get("inflight_attempt_id") != attempt_id):
                    raise ValueError("This demo was replaced before the update could start.")
                delivery = deliveries[index]
                result = await service.ingest(case.request(delivery, patient_id), progress, review=True,
                    processing_context={"patient_id": patient_id, "attempt_id": attempt_id, "run_id": run_id,
                        "step_index": index, "case_id": case.id, "mode": run["mode"],
                        "scenario_id": run.get("scenario_id"), "queue_version": run["queue_version"],
                        "queue_fingerprint": run["queue_fingerprint"], "total": len(deliveries),
                        "record_keys": list(delivery["recordKeys"])})
                current = service.store.demo_run(patient_id)
                if not current or current["run_id"] != run_id:
                    raise ValueError("This demo was replaced while the update was being prepared. Its result was not attached to the new demo.")
                proposal = result.get("proposal") or {}
                receipt = result.get("demo_receipt") or {}
                processing = result.get("processing") or {}
                if (processing.get("attempt_id") != attempt_id or receipt.get("attempt_id") != attempt_id
                        or processing.get("run_id") != run_id or processing.get("step_index") != index):
                    raise ValueError("This update has no saved result for the current demo attempt. Retry this update.")
                result["run_id"] = run_id
                result["message"] = ("This update could not be read. The confirmed patient information has been kept. Retry this update."
                                     if processing.get("status") in {"failed", "discarded"} else
                                     "Some records could not be read. Review the available information, then retry this update."
                                     if processing.get("targets_complete") is False else
                                     "This source was already received. No new review or patient publication was created."
                                     if receipt["outcome"] == "duplicate" else
                                     "This source was received without a new review proposal. The patient page has not been republished."
                                     if not proposal.get("proposal_id") else
                                     "The complete baseline record was received. Review it before sharing it with the patient."
                                     if run["mode"] == "historical_import" else
                                     f"Source record {index + 1} of {len(deliveries)} was received. Review it before sharing it with the patient.")
                return result
            except asyncio.CancelledError:
                # Leave the durable in-flight position intact. A new process
                # has no active job and can identify this as an interruption.
                raise
            except Exception as exc:
                service.store.fail_demo_step(patient_id, run_id, index, settings.redact(str(exc))[:900],
                    attempt_id=attempt_id)
                raise
        return start_job(patient_id, run_step, run_id=run_id)

    @app.post("/api/cases/{case_id}/advance", status_code=202)
    async def advance(case_id: str, body: DemoRequest = DemoRequest()):
        case = case_or_404(case_id)
        patient_id = body.patient_id or case.patient_id
        require_demo_idle(patient_id)
        require_review_finished(patient_id)
        current = checked_demo_run(case, patient_id, body)
        if body.reset:
            run = replace_demo_run(case, patient_id, "baseline", clear_patient=True)
            return receive_demo_step(case, patient_id, run, 0)
        if current and current.get("_unknown"):
            raise HTTPException(409, "The current demo cannot be identified safely. Choose Start over explicitly before continuing.")
        if current and current.get("_requires_restart"):
            raise HTTPException(409, "This demo uses an earlier source queue. Choose Start over explicitly to receive one source record per step.")
        if hospital_changes.external_source_keys(case, current, service.store.source_history(patient_id)):
            raise HTTPException(409, "A hospital system change was received, so the remaining story records are no longer sent. Reset this case to replay the original story.")
        run = persist_recovered_run(current) if current else replace_demo_run(case, patient_id, "baseline")
        index = run.get("inflight_delivery_index")
        if index is None:
            index = run["next_delivery_index"]
        return receive_demo_step(case, patient_id, run, index)

    @app.post("/api/cases/{case_id}/import", status_code=202)
    async def import_case(case_id: str, body: DemoRequest = DemoRequest()):
        case = case_or_404(case_id)
        if not body.catalog_signature:
            raise HTTPException(409, "The demo options are not confirmed. Refresh before importing the complete baseline history.")
        patient_id = body.patient_id or case.patient_id
        require_demo_idle(patient_id)
        require_review_finished(patient_id)
        current = checked_demo_run(case, patient_id, body)
        if current and (current.get("_unknown") or current.get("_requires_restart") or current.get("mode") in {"scenario", "change_branch", "historical_import"}) and not body.reset:
            raise HTTPException(409, "Importing the baseline history replaces this demo. Confirm Start over before importing it.")
        run = replace_demo_run(case, patient_id, "historical_import", clear_patient=body.reset)
        return receive_demo_step(case, patient_id, run, 0)

    @app.post("/api/cases/{case_id}/scenario", status_code=202)
    async def scenario(case_id: str, body: DemoRequest):
        case = case_or_404(case_id)
        if body.scenario_id not in case.scenarios:
            raise HTTPException(404, "Unknown scenario")
        if not body.catalog_signature:
            raise HTTPException(409, "The demo options are not confirmed. Refresh and review the latest source-record counts before starting a demo.")
        patient_id = body.patient_id or case.patient_id
        require_demo_idle(patient_id)
        require_review_finished(patient_id)
        current = checked_demo_run(case, patient_id, body)
        if current and current.get("_requires_restart") and not body.reset:
            raise HTTPException(409, "This demo uses an earlier source queue. Confirm Start over before selecting a new demo.")
        definition = case.scenarios[body.scenario_id]
        mode = "baseline" if definition["kind"] == "first_contact_and_incremental" else "scenario"
        selected_id = body.scenario_id if mode == "scenario" else None
        same = bool(current and current.get("mode") == mode and current.get("scenario_id") == selected_id)
        if same and not body.reset:
            raise HTTPException(409, "This demo is already selected. Continue its next update, or confirm Start over to replay it.")
        options = {option["scenario_id"]: option for option in switch_options(service.store, case, patient_id, current)}
        option = options.get(body.scenario_id)
        if option is None:
            received = {source["key"] for source in service.store.source_history(patient_id)}
            prefix = case.baseline[:definition.get("baselinePrefix", 0)]
            prefix_keys = {key for delivery in prefix for key in delivery["recordKeys"]}
            can_continue = bool(received) and received == prefix_keys
            option = {"can_continue": can_continue, "requires_reset": bool(received or current) and not can_continue}
        if option["requires_reset"] and not body.reset:
            raise HTTPException(409, "This demo starts from a different point. Confirm Start over before switching to it.")
        index = case.source_baseline_prefix(body.scenario_id) if option["can_continue"] and not body.reset else 0
        run = replace_demo_run(case, patient_id, mode, selected_id, index=index, clear_patient=body.reset)
        return receive_demo_step(case, patient_id, run, index)

    @app.post("/api/patients/{patient_id}/reset")
    async def reset(patient_id: str, body: DemoRequest = DemoRequest()):
        require_demo_idle(patient_id)
        persisted = service.store.demo_run(patient_id)
        case = cases.get((persisted or {}).get("case_id")) or next((c for c in cases.values() if c.patient_id == patient_id), None)
        current = resolve_run(service.store, case, patient_id) if case else persisted
        if (case and body.catalog_signature is not None
                and body.catalog_signature != case.scenario_catalog()["signature"]):
            raise HTTPException(409, "The demo options have changed. Refresh before resetting this case.")
        if "run_id" in body.model_fields_set and body.run_id != (current or {}).get("run_id"):
            raise HTTPException(409, "This demo has changed since this page was loaded. Refresh its current status before resetting it.")
        await service.reset(patient_id)
        return {"patient_id": patient_id, "status": "empty"}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        if job_id not in jobs: raise HTTPException(404, "Task not found. Refresh the patient pathway to see the saved result.")
        return jobs[job_id]

    web = Path(__file__).parent / "web"
    @app.get("/")
    def index(): return FileResponse(web / "index.html")
    # Role-specific templates share the same service and published state.
    @app.get("/clinician")
    def clinician_page(): return FileResponse(web / "index.html")
    @app.get("/clinician/playback/{patient_id}")
    def clinician_playback_page(patient_id: str): return FileResponse(web / "index.html")
    @app.get("/knowledge")
    def knowledge_page(): return FileResponse(web / "knowledge.html")
    @app.get("/flow")
    def case_flow_page(): return FileResponse(web / "case-flow.html")
    @app.get("/how")
    def how_it_works_page(): return FileResponse(web / "how-it-works.html")
    @app.get("/help")
    def user_guide_page():
        return FileResponse(web / "user-guide.html", headers={"Cache-Control": "no-store, max-age=0"})
    @app.get("/patient")
    def patient_page_without_id(): return FileResponse(web / "patient.html")
    @app.get("/patient/{patient_id}/playback")
    def patient_playback_page(patient_id: str): return FileResponse(web / "patient.html")
    patient_sections = {"care", "history", "contact", "reports", "appointments", "profile", "updates", "update-detail", "detail", "my-profile", "assessment", "step", "assistant", "learn-instructions", "learn-general", "language"}

    @app.get("/patient/{patient_id}/playback/{section}")
    def patient_playback_section_page(patient_id: str, section: str):
        if section not in patient_sections:
            raise HTTPException(404, "Patient playback page not found")
        return FileResponse(web / "patient.html")
    @app.get("/patient/{patient_id}/{section}")
    def patient_section_page(patient_id: str, section: str):
        if section not in patient_sections:
            raise HTTPException(404, "Patient page not found")
        return FileResponse(web / "patient.html")
    @app.get("/patient/{patient_id}")
    def patient_page(patient_id: str): return FileResponse(web / "patient.html")
    # The demo is edited and reloaded while two browser tabs are open. Do not
    # let a tab keep an older presentation bundle after a patient-facing fix.
    no_store = {"Cache-Control": "no-store, max-age=0"}
    @app.get("/ui/{asset_path:path}")
    def interface_asset(asset_path: str):
        asset_root = (web / "ui").resolve()
        candidate = (asset_root / asset_path).resolve()
        try:
            candidate.relative_to(asset_root)
        except ValueError:
            raise HTTPException(404, "Interface asset not found")
        if not candidate.is_file():
            raise HTTPException(404, "Interface asset not found")
        media_type = {".woff2": "font/woff2", ".svg": "image/svg+xml"}.get(candidate.suffix)
        return FileResponse(candidate, media_type=media_type, headers=no_store)
    @app.get("/app.js")
    def javascript(): return FileResponse(web / "app.js", media_type="text/javascript", headers=no_store)
    @app.get("/patient-ui.js")
    def patient_javascript(): return FileResponse(web / "patient-ui.js", media_type="text/javascript", headers=no_store)
    @app.get("/knowledge-admin.js")
    def knowledge_javascript(): return FileResponse(web / "knowledge-admin.js", media_type="text/javascript", headers=no_store)
    @app.get("/knowledge-media/{asset_path:path}")
    def knowledge_media(asset_path: str):
        media_root = (Path(__file__).resolve().parents[1] / "data" / "knowledge" / "media").resolve()
        candidate = (media_root / asset_path).resolve()
        try:
            candidate.relative_to(media_root)
        except ValueError:
            raise HTTPException(404, "Knowledge media not found")
        if not candidate.is_file():
            raise HTTPException(404, "Knowledge media not found")
        return FileResponse(candidate, headers=no_store)
    return app


app = create_app()
