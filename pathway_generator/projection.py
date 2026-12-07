"""Project reviewed, source-bound facts into a patient pathway.

This module makes no clinical decisions.  It groups evidence for an action, keeps
the source's time/status distinctions, and selects links from the fixed catalog.
In particular a document link is never an instruction to merge its entire content.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

from .models import BoundFact, SourceEnvelope
from .arrangement_resolution import confirmed_contact_completion, is_actual_contact
from .report_association import retained_report_versions
from .knowledge_matching import match_legacy_knowledge
from .instruction_applicability import annotate_applicability, fact_is_current_patient_task, fact_is_conditional_patient_task
from .episode_state import annotate_episode_state, explicit_closure_fact, track_state
from .temporal_instructions import temporal_fact_lines, unique_instant, local_day, FINNISH, MONTHS


PROJECTION_VERSION = "2.1.16"
SOURCE_DOCUMENT_METADATA_VERSION = "source-document-metadata-5"

# 病程线标题优先用记录里的 care_track_title；没有时由病程线名称生成，不按病例写死。
_TRACK_TITLES = {"general": "Recorded care"}
_PENDING = {"ordered", "planned", "booked", "conditional", "active"}
_TERMINAL = {"completed", "stopped", "cancelled", "refuted"}
_ACTUAL = {"performed", "final", "completed"}
_MERGE_RELATIONS = {
    "corroborates-same-arrangement", "performance-of", "based-on-order",
    "report-of", "fulfills-order", "fulfills-device-plan", "forwarded-from",
    "administrations-of", "updates-current-diagnosis", "fulfills-referral",
    "fulfills-monitoring-order", "stops-order",
}
_TRANSITION_RELATIONS = {
    "replaces-order", "stops-order", "closes-plan", "supersedes-plan",
    "continues-plan", "conditional-successor-plan", "advances-beyond-preparation-context",
}
from .knowledge_matching import load_diagnosis_concepts as _load_diagnosis_concepts
# 同一问题的不同写法放在知识目录数据里，代码不写具体疾病。
_DIAGNOSTIC_CONCEPTS = _load_diagnosis_concepts()
_OPERATIVE_ACTION_WORDS = {"incision", "drainage", "debridement", "excision", "resection", "repair", "amputation", "biopsy", "fixation"}


def _diagnostic_concern(name: str) -> str:
    # Vocabulary normalization identifies the stated concern; it does not make
    # a diagnosis or use a laboratory result to change a clinician's assessment.
    for concept, pattern in _DIAGNOSTIC_CONCEPTS:
        if pattern.search(name):
            return concept
    # Status words describe the clinician's certainty, not a separate disease.
    # This normalization also works for a problem absent from our demo cases.
    value = re.sub(r"\b(?:suspected|possible|confirmed|provisional|working|diagnosis|assessment|refuted)\b", " ", name, flags=re.I)
    return _normal_name(value)


@lru_cache(maxsize=4096)
def _timestamp(value: str | None) -> float:
    if not value:
        return float("-inf")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except ValueError:
        # Month-only plans retain their original precision and sort lexically in
        # the patient view. They are never interpreted as actual performance.
        return float("-inf")


@lru_cache(maxsize=4096)
def _normal_name(value: str) -> str:
    value = value.casefold().replace("–", " ").replace("-", " ")
    value = re.sub(r"magnetic resonance imaging|magnetic resonance", "mri", value)
    value = re.sub(r"polymerase chain reaction", "pcr", value)
    value = re.sub(r"debridement surgery|surgical debridement", "debridement", value)
    value = re.sub(r"intravenous", "iv", value)
    value = re.sub(r"\b(?:sampling|specimen|sample)\b", "sample", value)
    value = re.sub(r"\bresults\b", "result", value)
    value = re.sub(r"\b(?:report|result|request|order|ordered|booking|booked|appointment|procedure|performed|planned)\b", " ", value)
    return " ".join(re.findall(r"[\w]+", value))


@lru_cache(maxsize=4096)
def _activity_family(activity_type: str, fact_type: str, name: str) -> str:
    if activity_type in {"contact", "communication"} and (fact_type == "appointment" or re.search(r"\bcall\b|telephone|callback", name, re.I)):
        return "contact"
    return activity_type


def _family(fact: BoundFact) -> str:
    return _activity_family(fact.activity_type, fact.fact_type, fact.activity_name)


@lru_cache(maxsize=4096)
def _name_tokens(value: str) -> frozenset[str]:
    return frozenset(_normal_name(value).split())


def _event_time(fact: BoundFact) -> str | None:
    return fact.performed_start or fact.occurred_at or fact.scheduled_start


def _sort_fact(fact: BoundFact) -> tuple:
    return (_timestamp(fact.authored_at), fact.authored_at, fact.source_identity,
            fact.source_revision, fact.fact_id)


def _identity(fact: BoundFact) -> str:
    return "|".join(fact.source_identity)


def _links(fact: BoundFact, source_map: dict[str, SourceEnvelope]) -> list[dict]:
    source = source_map.get(fact.source_key)
    result = list(fact.source_links)
    if source:
        result.extend(source.links)
    return [dict(items) for items in sorted({tuple(sorted(link.items())) for link in result})]


def _link_target(link: dict) -> str | None:
    return link.get("recordKey") or link.get("sourceKey") or link.get("targetKey")


def _same_explicit(a: BoundFact, b: BoundFact) -> bool:
    return bool(a.explicit_id and a.explicit_id == b.explicit_id
                and a.source_identity[:2] == b.source_identity[:2]
                and not (a.episode_id and b.episode_id and a.episode_id != b.episode_id)
                and _family(a) == _family(b))


def _name_score(a: BoundFact, b: BoundFact) -> int:
    names = (_normal_name(a.activity_name), _normal_name(b.activity_name))
    tokens = [_name_tokens(a.activity_name), _name_tokens(b.activity_name)]
    for alternatives in ({"left", "right"}, {"foot", "knee", "brain", "chest", "abdomen"}):
        sides = [parts & alternatives for parts in tokens]
        if all(sides) and not sides[0] & sides[1]:
            return -1
    if names[0] == names[1] and names[0]:
        return 5
    else:
        if a.activity_type == "medication":
            generic = {"insulin", "mg", "g", "ml", "tablet", "tablets", "oral", "iv", "dose", "doses", "prescription", "administration", "medication"}
            tokens = [{word for word in parts - generic if not word.isdigit()} for parts in tokens]
        shared = tokens[0] & tokens[1]
        return 2 if shared and len(shared) / max(1, min(map(len, tokens))) >= .5 else 0


def _semantic_score(a: BoundFact, b: BoundFact) -> int:
    if a.episode_id and b.episode_id and a.episode_id != b.episode_id:
        return -1
    if a.care_track != b.care_track and "general" not in {a.care_track, b.care_track}:
        return -1
    if _family(a) != _family(b):
        return -1
    score = _name_score(a, b)
    if score < 0:
        return -1
    if a.scheduled_start and a.scheduled_start == b.scheduled_start:
        score += 4
    if _event_time(a) and _event_time(a) == _event_time(b):
        score += 2
    if a.encounter_id and a.encounter_id == b.encounter_id:
        score += 1
    return score


def _origin_score(current: BoundFact, original: BoundFact) -> int:
    # An exact quoted source paragraph plus a precise scheduling field can
    # distinguish two appointments even if extraction used a broad action type.
    score = max(0, _name_score(current, original)) + (2 if _family(current) == _family(original) else 0)
    if current.scheduled_start and original.scheduled_start:
        score += 20 if current.scheduled_start == original.scheduled_start else -2
    return score


def _issue(code: str, message: str, keys: list[str], **extra) -> dict:
    return {"code": code, "message": message, "source_keys": sorted(set(keys)), **extra}


def _actual_contact(fact: BoundFact) -> bool:
    return is_actual_contact(fact.model_dump())


def _verified_source(fact: BoundFact, source_map: dict[str, SourceEnvelope]):
    source = source_map.get(fact.source_key)
    if (not source or source.identity.token() != fact.source_identity
            or source.revisionId != fact.source_revision or source.operation == "retract"
            or fact.is_historical or fact.is_negated):
        return None
    return source


def _source_text(source: SourceEnvelope) -> str:
    return "\n".join(str(source.sourcePayload.get(key) or "") for key in ("content", "preparation", "originQuote"))


def _appointment_signature(fact: BoundFact, extra="") -> tuple[set, set, set]:
    # 作者不等于预约执行人；只读这条预约自身的名称和正文。
    text = " ".join((fact.activity_name, fact.text, str(extra))).casefold()
    roles = set()
    for role, pattern in (("nurse", r"\bnurses?\b"), ("doctor", r"\bdoctor\b|\bphysician\b|general practitioner"),
                          ("therapist", r"\btherapist\b|\bphysiotherapist\b")):
        if re.search(pattern, text):
            roles.add(role)
    modes = set()
    for mode, pattern in (("phone", r"\bcall\b|\btelephone\b|\bphone\b"),
                          ("video", r"\bvideo\b"), ("in-person", r"\bin.person\b|\battend\b|\bat reception\b")):
        if re.search(pattern, text):
            modes.add(mode)
    name = re.sub(r"follow[ -]?up", "followup", fact.activity_name.casefold())
    generic = {"nurse", "doctor", "physician", "general", "practitioner", "therapist", "physiotherapist",
               "telephone", "phone", "call", "contact", "appointment", "booking", "booked", "planned",
               "the", "a", "an", "with", "for", "of", "your", "patient"}
    purpose = set(re.findall(r"[a-z]+", name)) - generic
    return roles, purpose, modes


def _quote_binds_fact(fact: BoundFact, quote: str, source: SourceEnvelope) -> bool:
    if not quote or quote not in _source_text(source):
        return False
    if not any(value and (quote in value or value in quote) for value in [fact.text, *fact.evidence_quotes]):
        return False
    # 整份共享引文不能给另一日期或另一对象的事实借用此关系。
    own = set(re.findall(r"[a-z0-9]+", fact.text.casefold()))
    stated = set(re.findall(r"[a-z0-9]+", quote.casefold()))
    noise = {"the", "a", "an", "is", "are", "was", "were", "for", "on", "at", "to", "of", "your", "you",
             "has", "have", "been", "will", "be", "it", "that", "between", "from", "and", "in"}
    return bool(own - noise) and (own - noise).issubset(stated) and _quote_schedule_agrees(fact, quote)


def _quote_schedule_agrees(fact: BoundFact, quote: str) -> bool:
    """原句明写的日期、时钟不能与模型结构字段冲突；缺少的精度不补造。"""
    start, end = unique_instant(fact.scheduled_start), unique_instant(fact.scheduled_end)
    if not start:
        return False
    local = [stamp.astimezone(FINNISH) for stamp in (start, end) if stamp]
    clocks = {f"{int(hour):02d}:{minute}" for hour, minute in re.findall(r"\b(\d{1,2}):(\d{2})\b", quote)}
    if clocks and not {stamp.strftime("%H:%M") for stamp in local}.issubset(clocks):
        return False
    dates = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", quote))
    pattern = r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")(?:\s+(\d{4}))?\b"
    for day, month, year in re.findall(pattern, quote, re.I):
        dates.add(f"{year or local[0].year}-{MONTHS[month.casefold()]:02d}-{int(day):02d}")
    return not dates or {stamp.date().isoformat() for stamp in local}.issubset(dates)


def _appointment_recap_evidence(fact, source, facts):
    if re.search(r"\b(?:separate|additional|another|new)\b", fact.text, re.I):
        return False
    recap = re.compile(r"\b(?:unchanged|remains?|confirm(?:s|ed)?|existing|already)\b", re.I)
    roles, purpose, _mode = _appointment_signature(fact)
    for quote in fact.evidence_quotes:
        if not quote or quote not in _source_text(source):
            continue
        # 复述词和预约对象必须在同一句；不能从共享全文的休息／补水句借词。
        for sentence in re.split(r"(?<=[.!?])\s+|\n", quote):
            tokens = set(re.findall(r"[a-z]+", re.sub(r"follow[ -]?up", "followup", sentence.casefold())))
            actors, _aim, _method = _appointment_signature(fact.model_copy(update={"activity_name": "", "text": sentence}))
            scheduling = re.search(r"\b(?:arrangements?|appointments?|bookings?|booked|scheduled|arranged)\b", sentence, re.I)
            if (not recap.search(sentence) or not scheduling or not roles or actors != roles or not purpose.issubset(tokens)
                    or not _quote_schedule_agrees(fact, sentence)):
                continue
            same_source = [row for row in facts if row.source_key == fact.source_key and row.fact_type == "appointment"]
            if len(same_source) == 1:
                return True
            matching = [row for row in same_source if _quote_binds_fact(row, sentence, source)]
            if len(matching) == 1 and matching[0].fact_id == fact.fact_id:
                return True
    return False


def _corroboration_scope(fact, target, link, facts, source_map, groups) -> bool:
    """文档关系须限制到准确对象；提供了范围就逐项执行。"""
    owner = _verified_source(fact, source_map)
    destination = _verified_source(target, source_map)
    if not owner or not destination:
        return False
    if link.get("revisionId") and link["revisionId"] != target.source_revision:
        return False
    for field, value in zip(("targetSystemId", "targetSourcePatientId", "targetRecordId"), target.source_identity):
        if link.get(field) and link[field] != value:
            return False
    scoped = any(name in link for name in ("ownQuote", "targetText"))
    if scoped:
        if not link.get("revisionId") or fact.fact_type != "appointment" or target.fact_type != "appointment":
            return False
        for row, document, quote in ((fact, owner, link.get("ownQuote", "")),
                                      (target, destination, link.get("targetText", ""))):
            matching = [candidate for candidate in facts if candidate.source_key == row.source_key
                        and candidate.fact_type == "appointment" and _quote_binds_fact(candidate, quote, document)]
            if len(matching) != 1 or matching[0].fact_id != row.fact_id:
                return False
        return True
    if fact.fact_type == target.fact_type == "appointment":
        # 旧无分句关系只在两端各有唯一预约时沿用。多个预约不能借整份文档链接相连。
        for key in (fact.source_key, target.source_key):
            roots = {groups.root(i) for i, row in enumerate(facts)
                     if row.source_key == key and row.fact_type == "appointment"}
            if len(roots) != 1:
                return False
    return True


def _formal_appointment_identity(fact, source_map):
    source = _verified_source(fact, source_map)
    payload = source.sourcePayload if source else {}
    return (fact.fact_type == "appointment" and _family(fact) == "contact"
            and payload.get("recordType") == "HospitalArrangement"
            and bool(fact.explicit_id) and payload.get("arrangementId") == fact.explicit_id
            and all(unique_instant(payload.get(name)) == unique_instant(getattr(fact, field))
                    for name, field in (("scheduledStart", "scheduled_start"), ("scheduledEnd", "scheduled_end"))))


def _formal_appointment_anchor(fact, source_map):
    return (_formal_appointment_identity(fact, source_map)
            and bool(unique_instant(fact.scheduled_start)) and bool(unique_instant(fact.scheduled_end))
            and unique_instant(fact.scheduled_end) > unique_instant(fact.scheduled_start))


def _historical_appointment_versions(evidence, as_of, version):
    """只接调用方从准确已发布事实裁剪的证据；不读previous卡片或收到的原文。"""
    versions, conflicts = {}, set()
    for snapshot in evidence:
        prior = snapshot.get("view") or {}
        revision = snapshot.get("revision", prior.get("version"))
        if (not isinstance(revision, int) or revision >= version
                or _timestamp(prior.get("as_of")) > _timestamp(as_of)):
            continue
        source_rows = {row.get("key"): row for row in snapshot.get("appointment_sources", [])}
        for track in prior.get("tracks", []):
            for activity in track.get("activities", []):
                for raw in activity.get("facts", []):
                    if raw.get("fact_type") != "appointment":
                        continue
                    try:
                        fact = BoundFact.model_validate(raw)
                        row = source_rows[fact.source_key]
                        source = SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
                        if (not _formal_appointment_identity(fact, {source.key: source})
                                or any(_timestamp(value) > _timestamp(as_of) for value in
                                       (source.authoredAt, row.get("received_at"), source.revisionEffectiveAt, fact.received_at))):
                            continue
                    except (KeyError, TypeError, ValueError):
                        continue
                    token = (fact.source_identity, fact.source_revision, fact.fact_id)
                    item = (fact, source)
                    if token in versions and versions[token] != item:
                        conflicts.add(token)
                    versions[token] = item
    return [value for token, value in versions.items() if token not in conflicts]


def _recorded_appointment_anchors(facts, source_map, groups, *, historical_versions=(), lineage=()):
    anchors = {}
    for i, fact in enumerate(facts):
        if not _formal_appointment_identity(fact, source_map):
            continue
        source = source_map[fact.source_key]
        # 当前根身份不依赖仍有完整旧时段；更正可能只给新的准确开始时刻。
        versions = [(fact, source)]
        aliases = _structural_alias_keys(source, lineage) if lineage else {source.key}
        for old, old_source in historical_versions:
            if (old.source_key in aliases and old.source_identity == fact.source_identity
                    and old.source_revision != fact.source_revision and old.explicit_id == fact.explicit_id):
                versions.append((old, old_source))
        anchors.setdefault(groups.root(i), []).append((i, versions))
    return anchors


def _bind_recorded_appointment_notifications(facts, source_map, groups, *, historical_versions=(), lineage=()):
    """围绕可核验的正式预约识别复述；新增佐证不改变既有身份。"""
    anchors = _recorded_appointment_anchors(facts, source_map, groups,
        historical_versions=historical_versions, lineage=lineage)
    protected = set()
    matches = []
    for i, fact in enumerate(facts):
        source = _verified_source(fact, source_map)
        if (not source or fact.fact_type != "appointment" or _family(fact) != "contact"
                or fact.explicit_id or not fact.episode_id):
            continue
        relevant = {root: rows for root, rows in anchors.items()
                    if any(facts[j].source_identity[:2] == fact.source_identity[:2] for j, _versions in rows)
                    and groups.episodes[root] == {fact.episode_id}}
        if not relevant:
            continue
        # 有真实正式预约时，不能退回只看同刻同名的弱归并。
        protected.add(i)
        scoped_links = [link for link in _links(fact, source_map)
                        if link.get("relation") == "corroborates-same-arrangement"
                        and any(name in link for name in ("ownQuote", "targetText", "revisionId",
                                                          "targetSystemId", "targetSourcePatientId", "targetRecordId"))]
        if scoped_links and not any(
                _link_target(link) == target.source_key
                and groups.root(j) in relevant
                and _corroboration_scope(fact, target, link, facts, source_map, groups)
                for link in scoped_links for j, target in enumerate(facts)
                if target.fact_type == "appointment"):
            continue
        if fact.status not in _PENDING | {"completed", "performed", "final"}:
            continue
        if not _appointment_recap_evidence(fact, source, facts):
            continue
        roles, purpose, modes = _appointment_signature(fact)
        if not roles or not purpose:
            continue
        start, end = unique_instant(fact.scheduled_start), unique_instant(fact.scheduled_end)
        if not start or not end or end <= start:
            continue
        candidates = []
        for root, rows in relevant.items():
            for j, versions in rows:
                for anchor, anchor_source in versions:
                    if (not _formal_appointment_anchor(anchor, {anchor_source.key: anchor_source})
                            or anchor.organization_id != fact.organization_id
                            or anchor_source.unitId and source.unitId and anchor_source.unitId != source.unitId):
                        continue
                    if start != unique_instant(anchor.scheduled_start) or end != unique_instant(anchor.scheduled_end):
                        continue
                    # 只认通知当时已经存在的版本；更正后的通知不能凭旧钟点
                    # 重新建立身份，后来另一个预约也不能借这个旧窗口。
                    if (_timestamp(anchor.authored_at) > _timestamp(fact.authored_at)
                            or _timestamp(anchor.received_at) > _timestamp(fact.received_at)):
                        continue
                    if any(other.source_revision != anchor.source_revision
                           and anchor_source.key in _structural_alias_keys(other_source, lineage)
                           and _timestamp(other_source.revisionEffectiveAt or other.authored_at) <= _timestamp(fact.authored_at)
                           for other, other_source in versions):
                        continue
                    anchor_episode = anchor.episode_id or anchor_source.sourcePayload.get("conditionEpisodeId") or anchor_source.sourcePayload.get("episodeId")
                    if anchor_episode and anchor_episode != fact.episode_id:
                        continue
                    actor, aim, method = _appointment_signature(anchor, anchor_source.sourcePayload.get("location", ""))
                    if roles != actor or purpose != aim or modes and method and modes != method:
                        continue
                    if anchor.status in {"cancelled", "stopped"} and _sort_fact(fact) > _sort_fact(anchor):
                        continue
                    candidates.append((root, j))
        if len({root for root, _j in candidates}) == 1:
            matches.append((i, candidates[0][1]))
    # 先确认每个预约的身份，再允许完成证据在同一身份内共享。
    for i, j in matches:
        groups.confirm_appointment_identity(i, j)
    for i, j in matches:
        groups.join(i, j)
    return protected


class _Groups:
    def __init__(self, size: int, facts: list[BoundFact] | None = None,
                 contact_completion_pairs: set[tuple[int, int]] | None = None):
        self.parent = list(range(size))
        self.facts = facts or []
        self.episodes = [{fact.episode_id} if fact.episode_id else set() for fact in facts] if facts is not None else [set() for _ in range(size)]
        self.contact_completion_pairs = contact_completion_pairs
        # Appointment identity is separate from the other facts in a document.
        # A shared preparation paragraph may be related to two appointments,
        # but it must never make those appointments one activity.
        self.appointment_identity_members = [{i} if fact.fact_type == "appointment" else set()
                                             for i, fact in enumerate(facts or [])]
        self.appointment_members = [{i} if fact.fact_type == "appointment" else set()
                                    for i, fact in enumerate(facts or [])]
        self.contact_bookings = [{i} if fact.fact_type == "appointment" and _family(fact) == "contact" else set()
                                 for i, fact in enumerate(facts or [])]
        self.actual_contacts = [{i} if _actual_contact(fact) else set()
                                for i, fact in enumerate(facts or [])]

    def root(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def confirm_appointment_identity(self, i: int, j: int) -> bool:
        """确认同一预约的不同记录可以共享身份；弱匹配不能。"""
        a, b = self.root(i), self.root(j)
        if self.episodes[a] and self.episodes[b] and self.episodes[a] != self.episodes[b]:
            return False
        left_appointments = self.appointment_members[a] or ({i} if self.facts[i].fact_type == "appointment" else set())
        right_appointments = self.appointment_members[b] or ({j} if self.facts[j].fact_type == "appointment" else set())
        left = set().union(*(self.appointment_identity_members[index] for index in left_appointments)) if left_appointments else set()
        right = set().union(*(self.appointment_identity_members[index] for index in right_appointments)) if right_appointments else set()
        left_ids = {self.facts[index].explicit_id for index in left if self.facts[index].explicit_id}
        right_ids = {self.facts[index].explicit_id for index in right if self.facts[index].explicit_id}
        # Two different explicit appointment IDs are a hard identity boundary.
        # A singleton with no ID is only an unconfirmed identity, not evidence
        # that a strong same-appointment link is invalid.
        if left_ids and right_ids and left_ids.isdisjoint(right_ids):
            return False
        members = left | right
        for index in members:
            self.appointment_identity_members[index] = members
        return True

    def join(self, i: int, j: int) -> None:
        a, b = sorted((self.root(i), self.root(j)))
        # An unidentified linking fact cannot bridge two explicitly different
        # episodes, even when an order ID or a reused action name looks alike.
        if self.episodes[a] and self.episodes[b] and self.episodes[a] != self.episodes[b]:
            return
        if self.appointment_members[a] and self.appointment_members[b]:
            # A preparation or generic source link can join a fact to an
            # appointment, but cannot bridge two appointments whose identity
            # has not been explicitly established.
            if any(left not in self.appointment_identity_members[right]
                   for left in self.appointment_members[a]
                   for right in self.appointment_members[b]):
                return
        # 所有归并入口共用这一证据门槛。准备说明或其它中间事项也不能
        # 把未经确认的预约和实际电话间接连在一起。
        if self.contact_completion_pairs is not None and any(
            not any((actual, alias) in self.contact_completion_pairs
                    for alias in self.appointment_identity_members[booking])
            for actuals, bookings in ((self.actual_contacts[a], self.contact_bookings[b]),
                                      (self.actual_contacts[b], self.contact_bookings[a]))
            for actual in actuals for booking in bookings
        ):
            return
        self.parent[b] = a
        self.episodes[a] |= self.episodes[b]
        self.appointment_members[a] |= self.appointment_members[b]
        if self.contact_completion_pairs is not None:
            self.contact_bookings[a] |= self.contact_bookings[b]
            self.actual_contacts[a] |= self.actual_contacts[b]


def _structural_alias_keys(source: SourceEnvelope, lineage) -> set[str]:
    """当前版本只沿准确前驱取得旧键；失败后继不能反向借用旧发布事实。"""
    keys = {source.key}
    versions = {}
    for item in lineage:
        ref = item["source_ref"]
        if tuple(ref["source_identity"]) == source.identity.token():
            versions.setdefault(ref["source_revision"], []).append(item)
    revision, visited = source.predecessorRevisionId, set()
    while revision and revision not in visited:
        visited.add(revision)
        matches = versions.get(revision, [])
        if len(matches) != 1:
            break
        keys.add(matches[0]["source_ref"]["source_key"])
        revision = matches[0].get("predecessor_revision")
    return keys


def _group_facts(facts: list[BoundFact], source_map: dict[str, SourceEnvelope], issues: list[dict], *,
                 lineage=(), alias_sources=(), historical_versions=()) -> list[list[BoundFact]]:
    documents = source_document_metadata(list(source_map.values()), set(source_map), lineage=lineage, alias_sources=alias_sources)
    contact_facts = [fact.model_dump() for fact in facts if _family(fact) == "contact"]
    contact_completion_pairs = {
        (i, j) for i, actual in enumerate(facts)
        if _actual_contact(actual)
        for j, booking in enumerate(facts) if booking.fact_type == "appointment" and _family(booking) == "contact"
        if _same_explicit(actual, booking)
        or confirmed_contact_completion(actual.model_dump(), booking.model_dump(), documents, contact_facts)
    }
    groups = _Groups(len(facts), facts, contact_completion_pairs)
    formal_patients = {fact.source_identity[:2] for fact in facts if _formal_appointment_identity(fact, source_map)}
    by_key: dict[str, list[int]] = {}
    # Current revisions may be referenced by an older key. SourceEnvelope entries
    # for that record provide aliases without making the old revision current.
    identity_keys: dict[tuple, set[str]] = {}
    for source in source_map.values():
        identity_keys.setdefault(source.identity.token(), set()).add(source.key)
    for i, fact in enumerate(facts):
        aliases = (_structural_alias_keys(source_map[fact.source_key], lineage)
                   if lineage and fact.source_key in source_map else identity_keys.get(fact.source_identity, {fact.source_key}))
        for key in aliases:
            by_key.setdefault(key, []).append(i)

    event_options: dict[tuple, set[str]] = {}
    for fact in facts:
        if _event_time(fact):
            event_options.setdefault((fact.source_identity, _family(fact), _normal_name(fact.activity_name)), set()).add(_event_time(fact))

    for i, a in enumerate(facts):
        for j in range(i):
            b = facts[j]
            if _same_explicit(a, b):
                if a.fact_type == b.fact_type == "appointment":
                    groups.confirm_appointment_identity(i, j)
                groups.join(i, j)
                continue
            # 同一名称、时刻或就诊编号不能把预约当作实际电话的完成证据。
            # 有明确完成关系的电话在后面的专用归并中处理。
            if _family(a) == _family(b) == "contact" and (
                a.fact_type == "appointment" and _actual_contact(b)
                or b.fact_type == "appointment" and _actual_contact(a)
            ):
                continue
            if a.explicit_id or b.explicit_id or _family(a) != _family(b) or a.care_track != b.care_track:
                continue
            if (a.fact_type == b.fact_type == "appointment" and _family(a) == "contact"
                    and a.source_identity[:2] in formal_patients):
                # 正式预约存在时，后面按来源、完整时段和复述证据核对，
                # 不先靠同名同刻把未知身份连起来。
                continue
            if _normal_name(a.activity_name) != _normal_name(b.activity_name):
                continue
            same_record = a.source_identity == b.source_identity
            # An exact time/encounter is needed for cross-document event matching.
            # Same-day identical names alone cannot identify a repeated test.
            event = _event_time(a)
            exact_event = bool(event and event == _event_time(b))
            anchored = exact_event and bool(a.encounter_id and a.encounter_id == b.encounter_id and a.source_identity[:2] == b.source_identity[:2])
            unique_record_event = len(event_options.get((a.source_identity, _family(a), _normal_name(a.activity_name)), set())) <= 1
            if same_record and (exact_event or not _event_time(a) and not _event_time(b) or unique_record_event and (not _event_time(a) or not _event_time(b))):
                if a.fact_type == b.fact_type == "appointment":
                    groups.confirm_appointment_identity(i, j)
                groups.join(i, j)
            elif anchored and ("T" in event or a.activity_type == "procedure"):
                if a.fact_type == b.fact_type == "appointment":
                    groups.confirm_appointment_identity(i, j)
                groups.join(i, j)
            elif exact_event and a.source_key != b.source_key and a.activity_type in {"test", "procedure", "contact"}:
                issues.append(_issue("ambiguous_activity_match", "Similar recorded actions lack enough identity evidence to combine safely.", [a.source_key, b.source_key]))

    operative_sources = {key for key, src in source_map.items() if re.search(r"operative (?:note|report|record)", str(src.sourcePayload.get("documentType", "")), re.I)}
    for key in operative_sources:
        indexes = [i for i, f in enumerate(facts) if f.source_key == key and f.activity_type == "procedure"]
        actuals = [i for i in indexes if facts[i].fact_type == "procedure" and facts[i].status in _ACTUAL and not facts[i].is_negated]
        for offset, i in enumerate(actuals):
            for j in actuals[:offset]:
                a, b = facts[i], facts[j]
                shared_action = set(_normal_name(a.activity_name).split()) & set(_normal_name(b.activity_name).split()) & _OPERATIVE_ACTION_WORDS
                if not a.explicit_id and not b.explicit_id and _event_time(a) and _event_time(a) == _event_time(b) and shared_action and _name_score(a, b) > 0:
                    groups.join(i, j)
        main_actions = {groups.root(i): i for i in actuals}
        if len(main_actions) == 1:
            main = next(iter(main_actions.values()))
            for i in indexes:
                f = facts[i]
                if (f.fact_type in {"result", "outcome"} or f.is_negated) and not f.explicit_id and _name_score(f, facts[main]) >= 0:
                    groups.join(i, main)

    for i, fact in enumerate(facts):
        source = source_map.get(fact.source_key)
        payload = source.sourcePayload if source else {}
        origin, quote = payload.get("originDocumentId"), payload.get("originQuote")
        if payload.get("recordType") != "HospitalArrangement" or not origin or not quote:
            continue
        anchor = " ".join(str(quote).split())
        matched = []
        for j in by_key.get(origin, []):
            candidate = facts[j]
            if any(len(exact := " ".join(q.split())) >= 12 and (exact in anchor or anchor in exact) for q in candidate.evidence_quotes):
                matched.append(j)
        arrangements = {groups.root(j): j for j in matched if facts[j].fact_type in {"appointment", "order"} and (
            _family(facts[j]) == _family(fact) or fact.fact_type == facts[j].fact_type == "appointment")}
        preferred = {root: j for root, j in arrangements.items() if fact.fact_type == facts[j].fact_type}
        arrangements = preferred or arrangements
        ranked_origins = sorted(arrangements.values(), key=lambda j: (-_origin_score(fact, facts[j]), j))
        chosen = ranked_origins[0] if ranked_origins and (len(ranked_origins) == 1 or _origin_score(fact, facts[ranked_origins[0]]) > _origin_score(fact, facts[ranked_origins[1]])) else None
        if chosen is not None:
            if fact.fact_type == facts[chosen].fact_type == "appointment":
                if not groups.confirm_appointment_identity(i, chosen):
                    issues.append(_issue("ambiguous_arrangement_origin", "The linked records point to more than one appointment; their identities remain separate.", [fact.source_key, facts[chosen].source_key]))
                    continue
            groups.join(i, chosen)
            # Only exact clauses inside that one arrangement's origin paragraph
            # supply its preparation/callback instructions. Other acts in the
            # document and independently performed care remain independent.
            for j in matched:
                if facts[j].fact_type == "instruction" and len(arrangements) == 1:
                    groups.join(i, j)
        elif not arrangements:
            # The source paragraph itself is one explicit transfer/device/care
            # arrangement whose constituent instructions have no separate order
            # ID. This never pulls in performed procedures or prescriptions.
            for j in matched:
                if facts[j].fact_type in {"instruction", "work_plan", "communication"}:
                    groups.join(i, j)
        elif len(arrangements) > 1:
            issues.append(_issue("ambiguous_arrangement_origin", "The quoted arrangement paragraph contains several candidate actions; its identity needs reconciliation.", [fact.source_key, origin]))

    for i, fact in enumerate(facts):
        candidates = []
        target_keys = []
        for link in _links(fact, source_map):
            relation, target = link.get("relation"), _link_target(link)
            if relation not in _MERGE_RELATIONS or not target:
                continue
            if relation == "administrations-of" and fact.fact_type != "administration":
                continue
            if relation == "stops-order" and (fact.fact_type != "order" or fact.status != "stopped"):
                continue
            target_keys.append(target)
            if any(groups.root(j) == groups.root(i) and _family(facts[j]) == _family(fact) for j in by_key.get(target, [])):
                continue
            linked = [(j, _semantic_score(fact, facts[j]), relation, target) for j in by_key.get(target, []) if groups.root(j) != groups.root(i)]
            linked = [(j, score, rel, key) for j, score, rel, key in linked if score >= 0]
            if relation == "corroborates-same-arrangement":
                linked = [(j, score, rel, key) for j, score, rel, key in linked
                          if _corroboration_scope(fact, facts[j], link, facts, source_map, groups)]
            linked = [(j, score, rel, key) for j, score, rel, key in linked if not (
                _family(fact) == _family(facts[j]) == "contact"
                and (fact.fact_type == "appointment" and _actual_contact(facts[j])
                     or facts[j].fact_type == "appointment" and _actual_contact(fact))
            ) or confirmed_contact_completion(
                (facts[j] if fact.fact_type == "appointment" else fact).model_dump(),
                (fact if fact.fact_type == "appointment" else facts[j]).model_dump(), documents, contact_facts)]
            if relation in {"administrations-of", "stops-order", "based-on-order", "fulfills-order", "fulfills-monitoring-order"}:
                orders = [candidate for candidate in linked if facts[candidate[0]].fact_type == "order"]
                linked = orders or linked
            if relation == "updates-current-diagnosis":
                linked = [(j, score, rel, key) for j, score, rel, key in linked if facts[j].fact_type == "diagnosis" and fact.fact_type == "diagnosis" and not fact.is_historical and _diagnostic_concern(fact.activity_name) == _diagnostic_concern(facts[j].activity_name)]
            if relation == "corroborates-same-arrangement" and fact.fact_type == "appointment":
                appointments = [candidate for candidate in linked if facts[candidate[0]].fact_type == "appointment"]
                linked = appointments or linked
            candidates.extend(linked)
        # Consider all relevant document links together: processing two links one
        # at a time could otherwise join two distinct orders through one vague
        # result. Several facts already known to be one action count only once.
        roots: dict[int, tuple] = {}
        for candidate in candidates:
            j, score, _, _ = candidate
            root = groups.root(j)
            if root not in roots or score > roots[root][1]:
                roots[root] = candidate
        ranked = sorted(roots.values(), key=lambda item: (-item[1], item[0]))
        if not ranked:
            continue
        best = ranked[0]
        relation = best[2]
        names_support = _name_score(fact, facts[best[0]]) > 0
        strong = best[1] >= 4 and names_support or relation == "updates-current-diagnosis"
        unique_typed = len(ranked) == 1 and (
            names_support and best[1] >= 2 and relation in {"report-of", "performance-of", "fulfills-order", "based-on-order", "administrations-of", "fulfills-device-plan", "fulfills-referral", "fulfills-monitoring-order", "forwarded-from", "corroborates-same-arrangement", "stops-order"}
            or relation == "fulfills-order" and fact.fact_type in {"order", "result", "procedure"}
        )
        if (strong or unique_typed) and (len(ranked) == 1 or best[1] > ranked[1][1]):
            if relation == "corroborates-same-arrangement" and fact.fact_type == facts[best[0]].fact_type == "appointment":
                if not groups.confirm_appointment_identity(i, best[0]):
                    issues.append(_issue("ambiguous_activity_link", "The link points to more than one appointment; their identities remain separate.", [fact.source_key, facts[best[0]].source_key], relation=relation))
                    continue
            groups.join(i, best[0])
            # Distinct typed links can identify the booking and the order it
            # fulfills. A second target under the same relation remains ambiguous.
            for other_relation in {item[2] for item in ranked} - {relation}:
                related = [item for item in ranked if item[2] == other_relation and _name_score(fact, facts[item[0]]) > 0]
                if len(related) == 1 and other_relation in {"fulfills-order", "based-on-order", "report-of", "corroborates-same-arrangement"}:
                    if other_relation == "corroborates-same-arrangement" and fact.fact_type == facts[related[0][0]].fact_type == "appointment":
                        if not groups.confirm_appointment_identity(i, related[0][0]):
                            continue
                    groups.join(i, related[0][0])
        elif names_support and fact.fact_type in {"order", "appointment", "procedure", "result", "administration", "diagnosis"}:
            issues.append(_issue("ambiguous_activity_link", "The source links identify several possible actions or lack matching action details; the actions remain separate.", [fact.source_key, *target_keys], relation=relation, fact_id=fact.fact_id, activity_name=fact.activity_name))

    protected_notifications = _bind_recorded_appointment_notifications(facts, source_map, groups,
        historical_versions=historical_versions, lineage=lineage)

    # 预约身份已经核验后，再按完成证据处理实际电话。
    for i, fact in enumerate(facts):
        if not _actual_contact(fact):
            continue
        candidates = {}
        for j, other in enumerate(facts):
            if groups.root(i) == groups.root(j) or _family(other) != "contact" or other.source_identity[:2] != fact.source_identity[:2]:
                continue
            if confirmed_contact_completion(fact.model_dump(), other.model_dump(), documents, contact_facts):
                candidates[groups.root(j)] = j
        if len(candidates) == 1:
            groups.join(i, next(iter(candidates.values())))

    # 时间和目的只帮助核对仍在计划中的预约通知，不能传递实际电话的完成状态。
    actual_contact_groups = {groups.root(i) for i, fact in enumerate(facts) if _actual_contact(fact)}
    for i, fact in enumerate(facts):
        if (i in protected_notifications or fact.source_identity[:2] in formal_patients
                or fact.explicit_id or fact.fact_type != "appointment" or _family(fact) != "contact"
                or fact.status not in _PENDING or not fact.scheduled_start or "T" not in fact.scheduled_start
                or groups.root(i) in actual_contact_groups):
            continue
        candidates = {}
        for j, other in enumerate(facts):
            if (j in protected_notifications or other.source_identity[:2] in formal_patients
                    or groups.root(i) == groups.root(j) or other.fact_type != "appointment"
                    or other.status not in _PENDING or _family(other) != "contact"
                    or other.source_identity[:2] != fact.source_identity[:2] or groups.root(j) in actual_contact_groups):
                continue
            if other.scheduled_start == fact.scheduled_start and _name_score(fact, other) > 0:
                candidates[groups.root(j)] = j
        if len(candidates) == 1:
            candidate = next(iter(candidates.values()))
            if groups.confirm_appointment_identity(i, candidate):
                groups.join(i, candidate)
        elif len(candidates) > 1:
            issues.append(_issue("ambiguous_activity_match", "Several appointments share this time and purpose; the notification remains separate.", [fact.source_key, *(facts[j].source_key for j in candidates.values())]))

    operative_acts = [i for i, f in enumerate(facts) if f.source_key in operative_sources and f.fact_type == "procedure" and f.status in _ACTUAL and not f.is_negated]
    for i, fact in enumerate(facts):
        source = source_map.get(fact.source_key)
        document_type = str(source.sourcePayload.get("documentType", "")) if source else ""
        retrospective = fact.is_historical or re.search(r"discharge summary|postoperative review", document_type, re.I)
        planned_procedure = fact.status in {"planned", "ordered", "booked"} and fact.encounter_id and _event_time(fact)
        if not (retrospective or planned_procedure) or fact.fact_type != "procedure" or fact.is_negated or fact.explicit_id:
            continue
        candidates = {}
        for j in operative_acts:
            original = facts[j]
            if groups.root(i) == groups.root(j) or original.source_identity[:2] != fact.source_identity[:2] or not _event_time(original):
                continue
            shared_action = set(_normal_name(fact.activity_name).split()) & set(_normal_name(original.activity_name).split()) & _OPERATIVE_ACTION_WORDS
            original_source = source_map.get(original.source_key)
            same_episode = bool(source and original_source and source.sourcePayload.get("conditionEpisodeId") and source.sourcePayload.get("conditionEpisodeId") == original_source.sourcePayload.get("conditionEpisodeId"))
            same_dated_event = bool(_event_time(fact) and _event_time(fact)[:10] == _event_time(original)[:10])
            same_encounter = bool(fact.encounter_id and fact.encounter_id == original.encounter_id)
            anchored = same_dated_event and (retrospective or same_encounter) or retrospective and same_episode
            if anchored and shared_action and _name_score(fact, original) > 0:
                candidates[groups.root(j)] = j
        if len(candidates) == 1:
            groups.join(i, next(iter(candidates.values())))
        elif len(candidates) > 1:
            issues.append(_issue("ambiguous_activity_match", "The retrospective procedure description could refer to more than one recorded operation.", [fact.source_key, *(facts[j].source_key for j in candidates.values())]))

    result: dict[int, list[BoundFact]] = {}
    for i, fact in enumerate(facts):
        result.setdefault(groups.root(i), []).append(fact)
    return [sorted(group, key=_sort_fact) for group in result.values()]


def _presentation_kind(fact: BoundFact, source_map: dict[str, SourceEnvelope]) -> str | None:
    """Identify non-action context and unscheduled instructions for display.

    This is a presentation bundle, not event identity. Diagnoses, orders, tests,
    prescriptions, procedures and scheduled/identified actions never enter it.
    Every constituent fact retains its own status, time and source evidence.
    """
    if fact.explicit_id or fact.scheduled_start or fact.performed_start:
        return None
    if fact.fact_type in {"symptom", "context"} and not fact.patient_action:
        return "context"
    source = source_map.get(fact.source_key)
    document_type = str(source.sourcePayload.get("documentType", "")) if source else ""
    assessment_document = bool(re.search(r"triage|assessment|consult|review|follow.up|baseline", document_type, re.I))
    if assessment_document and not fact.patient_action and (fact.fact_type == "measurement" and fact.activity_type == "measurement" or fact.fact_type == "result" and fact.activity_type == "procedure"):
        return "context"
    if fact.fact_type == "instruction" and fact.activity_type in {"communication", "care", "contact"}:
        return "instructions"
    return None


def _merge_same_slot_bookings(groups: list[list[BoundFact]]) -> list[list[BoundFact]]:
    """同一次预约被拆成几组（“已约医生”“当面评估”“到达说明＋完成记录”）时并回已完成的那一组。

    只并只含预约、且全部仍是“已约／计划”的组；它的来源记录必须也出现在那个已完成的组里，
    时间相同到分钟，或它本身没有时间而能对上的已完成预约正好一个。否则不猜。
    """
    def minute(value):
        return str(value)[:16] if value and "T" in str(value) else None

    done = []
    for index, group in enumerate(groups):
        completed = [fact for fact in group if fact.fact_type == "appointment" and fact.status in {"completed", "performed"}
                     and minute(fact.scheduled_start)]
        if completed:
            done.append((index, {minute(fact.scheduled_start) for fact in completed},
                         {fact.source_key for fact in group}, {fact.care_track for fact in group}))
    if not done:
        return groups
    target_of: dict[int, int] = {}
    for index, group in enumerate(groups):
        if any(index == item[0] for item in done):
            continue
        if not group or any(fact.fact_type != "appointment" or fact.status not in {"booked", "planned"} or fact.is_negated
                            for fact in group):
            continue
        times = {minute(fact.scheduled_start) for fact in group} - {None}
        days = {str(fact.scheduled_start)[:10] for fact in group
                if fact.scheduled_start and "T" not in str(fact.scheduled_start)}
        sources = {fact.source_key for fact in group}
        tracks = {fact.care_track for fact in group}
        candidates = [item for item in done if sources <= item[2] and tracks & item[3]
                      and (not times or (len(times) == 1 and times <= item[1]))]
        if not candidates and not times and len(days) == 1:
            # 另一份记录只写了日期（“护士 2 月 10 日会来电”）：当天这条病程线上正好一个已完成的预约时，就是它。
            day = next(iter(days))
            same_day = [item for item in done if tracks & item[3] and any(slot.startswith(day) for slot in item[1])]
            candidates = same_day if len(same_day) == 1 else []
        if len(candidates) == 1:
            target_of[index] = candidates[0][0]
    if not target_of:
        return groups
    merged = [list(group) for group in groups]
    for index, target in target_of.items():
        merged[target].extend(merged[index])
        merged[index] = []
    return [group for group in merged if group]


def _compact_presentations(groups: list[list[BoundFact]], source_map: dict[str, SourceEnvelope]) -> list[tuple[list[BoundFact], str | None]]:
    bundles: dict[tuple, list[list[BoundFact]]] = {}
    result = []
    for group in groups:
        kinds = {_presentation_kind(f, source_map) for f in group}
        origins = {(f.source_identity, f.care_track, f.phase, f.episode_id) for f in group}
        if len(kinds) == len(origins) == 1 and None not in kinds:
            kind = next(iter(kinds))
            bundles.setdefault((kind, *next(iter(origins))), []).append(group)
        else:
            result.append((group, None))
    for key, members in bundles.items():
        combined = sorted([fact for group in members for fact in group], key=_sort_fact)
        kind = key[0] if len({_normal_name(f.activity_name) for f in combined}) > 1 else None
        result.append((combined, kind))
    return result


def _aliases(group: list[BoundFact]) -> list[str]:
    result = set()
    for fact in group:
        family, name = _family(fact), _normal_name(fact.activity_name)
        if fact.explicit_id:
            result.add("explicit|" + "|".join(fact.source_identity[:2]) + "|" + family + "|" + fact.explicit_id)
        result.add("record|" + _identity(fact) + "|" + family + "|" + name)
        if _event_time(fact):
            result.add("event|" + _identity(fact) + "|" + family + "|" + name + "|" + _event_time(fact))
            if fact.encounter_id and ("T" in _event_time(fact) or fact.activity_type == "procedure"):
                result.add("encounter|" + "|".join(fact.source_identity[:2]) + "|" + fact.care_track + "|" + family + "|" + name + "|" + fact.encounter_id + "|" + _event_time(fact))
    episodes = {fact.episode_id for fact in group if fact.episode_id}
    if len(episodes) == 1:
        scope = "|episode-scope|" + next(iter(episodes))
        result = {alias + scope for alias in result}
    return sorted(result)


def _activity_id(patient_id: str, group: list[BoundFact], previous_activities: list[dict], used: set[str], source_map: dict[str, SourceEnvelope] | None = None) -> tuple[str, list[str]]:
    aliases = _aliases(group)
    episodes = {fact.episode_id for fact in group if fact.episode_id}
    def previous_episodes(activity):
        result = set(activity.get("episode_ids", []))
        for fact in activity.get("facts", []):
            source = (source_map or {}).get(fact.get("source_key"))
            episode = fact.get("episode_id") or (source.sourcePayload.get("conditionEpisodeId") or source.sourcePayload.get("episodeId") if source else None)
            if episode: result.add(str(episode))
        return result
    def matches_alias(alias, activity):
        prior = activity.get("identity_aliases", [])
        # Before this schema upgrade, saved aliases did not include an episode.
        # Recover the known source scope before retaining that existing card ID.
        return alias in prior or alias.split("|episode-scope|", 1)[0] in prior
    matches = [a for a in previous_activities if a["id"] not in used
               and not (episodes and previous_episodes(a) and episodes.isdisjoint(previous_episodes(a)))
               and any(matches_alias(alias, a) for alias in aliases)]
    precise = [a for a in matches if any(matches_alias(alias, a) and not alias.startswith("record|") for alias in aliases)]
    # A source record can contain several facts that initially share one card.
    # When a later update separates them, a record-only child must not reclaim
    # the parent's ID from the more precise activity (explicit/event/encounter
    # identity). Otherwise both children can receive the same ID and one is
    # overwritten by patient-facing ID lookups.
    if precise or any(not alias.startswith("record|") for alias in aliases):
        matches = precise
    # 完成来源到达后，预约和实际联系可由明确证据收敛。优先保留预约的
    # 稳定身份，让此前已经打开的预约继续指向这件事，而不是消失。
    appointment_keys = {"explicit|" + "|".join(f.source_identity[:2]) + "|" + _family(f) + "|" + f.explicit_id
                        for f in group if f.fact_type == "appointment" and f.explicit_id}
    appointment_aliases = [alias for alias in aliases if alias.split("|episode-scope|", 1)[0] in appointment_keys]
    booking_matches = [activity for activity in matches if any(matches_alias(alias, activity) for alias in appointment_aliases)]
    if len(booking_matches) == 1:
        return booking_matches[0]["id"], aliases
    # One unambiguous prior card is safe to retain through a correction. Multiple
    # prior cards being consolidated receive the deterministic canonical ID.
    if len(matches) == 1:
        return matches[0]["id"], aliases
    anchor = appointment_aliases[0] if len(appointment_aliases) == 1 else next((alias for alias in aliases if alias.startswith("explicit|")), next((alias for alias in aliases if alias.startswith("encounter|")), next((alias for alias in aliases if alias.startswith("event|")), aliases[0])))
    return "act-" + sha256((patient_id + "|" + anchor).encode()).hexdigest()[:20], aliases


def _status(group: list[BoundFact], documents: dict | None = None) -> tuple[str, BoundFact]:
    candidates = [fact for fact in group if not fact.is_historical]
    candidates = candidates or group
    # A witnessed dose and a pharmacy supply do not change the status of the
    # prescription. They remain separate, visible evidence on the medication.
    if group[0].activity_type == "medication":
        orders = [f for f in candidates if f.fact_type == "order"]
        candidates = orders or candidates
    elif group[0].activity_type == "procedure":
        performed = [f for f in candidates if f.fact_type == "procedure" and f.status in _ACTUAL and not f.is_negated]
        if performed:
            latest_time = max(_timestamp(f.authored_at) for f in performed)
            latest = max((f for f in performed if _timestamp(f.authored_at) == latest_time), key=lambda f: (len(f.activity_name), _sort_fact(f)))
            return latest.status, latest
        procedure_facts = [f for f in candidates if f.fact_type in {"procedure", "order"}]
        candidates = procedure_facts or candidates
    # A scheduled arrangement is the authoritative state for a visit or
    # collection slot. Preparation wording is often repeated in a clinical
    # note and must not turn a booked appointment into a reported activity.
    appointments = [f for f in candidates if f.fact_type == "appointment"]
    if appointments:
        confirmed_calls = [f for f in candidates if any(
            confirmed_contact_completion(f.model_dump(), appointment.model_dump(), documents or {}, [candidate.model_dump() for candidate in candidates])
            for appointment in appointments)]
        if confirmed_calls and not any(f.status in _ACTUAL | {"cancelled", "stopped"} for f in appointments):
            return max(confirmed_calls, key=_sort_fact).status, max(confirmed_calls, key=_sort_fact)
        latest_appointment = max(appointments, key=_sort_fact)
        actual_appointments = [f for f in appointments if f.status in _ACTUAL and not f.is_negated]
        if latest_appointment.status in {"booked", "planned", "ordered", "reported", "unknown"} and actual_appointments:
            latest_appointment = max(actual_appointments, key=_sort_fact)
        return latest_appointment.status, latest_appointment
    latest = max(candidates, key=_sort_fact)
    # A later recap of a plan must not undo independently documented performance.
    actual = [f for f in candidates if f.status in _ACTUAL and not f.is_negated]
    if latest.status in {"planned", "ordered", "booked", "reported", "unknown"} and actual:
        latest = max(actual, key=_sort_fact)
    return latest.status, latest


def _stable_activity_name(group: list[BoundFact], controlling: BoundFact) -> str:
    """预约沿用患者最早知道的名称；后来的完成记录可能被起成别的名字（如 “Missed … callback”）。"""
    appointments = [fact for fact in group if fact.fact_type == "appointment" and not fact.is_negated and fact.activity_name]
    if controlling.fact_type == "appointment" and len(appointments) > 1:
        return min(appointments, key=_sort_fact).activity_name
    return controlling.activity_name


def _covered_preparation_instruction(fact: dict, activity: dict, activities: list[dict]) -> bool:
    """Keep an appointment's preparation with that appointment, not as a second task."""
    if fact.get("fact_type") != "instruction":
        return False
    if fact.get("status") not in _PENDING or not re.search(r"prepar|arrival|bring|reception|check.?in", fact.get("activity_name", "") + " " + fact.get("text", ""), re.I):
        return False
    instruction_tokens = _name_tokens(fact.get("activity_name", ""))
    for candidate in activities:
        if candidate is activity or candidate.get("track_id") != activity.get("track_id"):
            continue
        if candidate.get("activity_type") not in {"contact", "appointment", "test", "procedure"}:
            continue
        if candidate.get("status") not in _PENDING | {"completed", "performed", "cancelled", "stopped"}:
            continue
        appointment_facts = [row for row in candidate.get("facts", []) if row.get("fact_type") == "appointment"]
        if not appointment_facts:
            continue
        if not set(activity.get("source_keys", [])).intersection(candidate.get("source_keys", [])):
            continue
        candidate_tokens = _name_tokens(candidate.get("title", ""))
        if instruction_tokens.intersection(candidate_tokens) or "preparation" in instruction_tokens:
            return True
    return False


def _latest_field(group: list[BoundFact], field: str) -> str | None:
    return next((getattr(fact, field) for fact in reversed(group) if getattr(fact, field)), None)


def _load_catalog(path: Path | None, *, snapshot: dict | None = None) -> tuple[dict[str, dict], str]:
    if path is None:
        if snapshot is None:
            from .knowledge_publication import load_published_knowledge_snapshot
            snapshot = load_published_knowledge_snapshot()
        catalog = snapshot["links"]
        version = snapshot["snapshot_id"]
    else:
        catalog = json.loads(path.read_text(encoding="utf-8"))
        version = catalog["version"]
    sources = {s["sourceId"]: s for s in catalog["sources"]}
    entries = {e["knowledgeId"]: {**deepcopy(e), "source": deepcopy(sources[e["sourceId"]]), "catalogId": catalog["catalogId"], "catalogVersion": version} for e in catalog["entries"] if e.get("sourceId") in sources}
    return entries, version


def source_document_metadata(sources: list[SourceEnvelope], source_keys: set[str], *, lineage=(), alias_sources=(), coverage=None) -> dict:
    """Copy only source metadata for facts visible in a particular snapshot."""
    if coverage is not None:
        if not coverage.complete:
            raise ValueError("The exact published source coverage could not be recovered")
        sources = [SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
                   for row in coverage.current_sources]
        lineage = coverage.lineage
        alias_sources = [SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
                         for row in coverage.historical_sources]
    source_map = {source.key: source for source in sources}
    structural = {}
    for item in lineage:
        ref = item["source_ref"]
        structural.setdefault((tuple(ref["source_identity"]), ref["source_revision"]), []).append(item)
    verified_alias_sources = {source.key: source for source in [*sources, *alias_sources]}
    def record_aliases(source):
        # 只沿已接收的明确前驱版本找身份；不复制旧版本的护理内容。
        identifier = source.sourcePayload.get("arrangementId")
        aliases, revision, visited = [], source.predecessorRevisionId, set()
        while identifier and revision and revision not in visited:
            visited.add(revision)
            matches = [old for old in verified_alias_sources.values() if old.identity == source.identity
                       and old.revisionId == revision and _timestamp(old.authoredAt) <= _timestamp(source.authoredAt)]
            structures = structural.get((source.identity.token(), revision), [])
            if len(matches) > 1 or len(structures) > 1:
                break
            if matches:
                old = matches[0]
                # 纯版本链不能证明旧预约编号；只消费准确成功旧版本中的编号。
                if old.sourcePayload.get("arrangementId") != identifier:
                    break
                aliases.append({"key": old.key, "source_identity": list(old.identity.token()),
                                "source_revision": old.revisionId, "arrangementId": identifier})
                revision = old.predecessorRevisionId
            elif structures:
                revision = structures[0].get("predecessor_revision")
            else:
                break
        return aliases
    documents = {
        key: {
            "metadata_version": SOURCE_DOCUMENT_METADATA_VERSION,
            "key": key, "source_identity": list(source_map[key].identity.token()),
            "source_revision": source_map[key].revisionId,
            "predecessor_revision": source_map[key].predecessorRevisionId,
            "operation": source_map[key].operation,
            "author_role": source_map[key].authorRole,
            "authored_at": source_map[key].authoredAt,
            "clinical_time": source_map[key].clinicalTime,
            "clinical_time_meaning": source_map[key].clinicalTimeMeaning,
            "links": deepcopy(source_map[key].links),
            "record_aliases": record_aliases(source_map[key]),
            **{field: deepcopy(source_map[key].sourcePayload[field]) for field in (
                "documentType", "recordType", "encounterId", "conditionEpisodeId", "episodeId",
                "content", "reportId", "reportIdentifier", "specimenId", "orderId",
                "correctionReason", "changeReason", "amendmentReason",
                "preparation", "scheduledStart", "scheduledEnd", "arrangementId",
                "status", "completionSourceId", "completionSourceRevision", "completionRevisionId", "completionQuote", "completionEvidenceClinicalTime", "completionTimeMeaning",
                "kind", "criteriaConfirmed", "implementationEvidenceSourceId", "implementationQuote",
                # 检验报告随附的结构化结果：页面和通知都从这里读，不依赖它被整理到哪一条事实上。
                "diagnosticReport",
            ) if field in source_map[key].sourcePayload},
        }
        for key in sorted(source_keys) if key in source_map
    }
    if coverage is not None and coverage.historical_relation_facts:
        identity_facts = [*coverage.historical_relation_facts, *coverage.historical_appointment_facts]
        keys = {fact.source_key for fact in identity_facts}
        references = source_document_metadata(list(alias_sources), keys)
        for fact in identity_facts:
            if fact.source_key in references:
                references[fact.source_key].setdefault("scheduling_identity_facts", []).append(fact.model_dump(mode="json"))
        from .scheduling_responsibility import retain_scheduling_references
        retain_scheduling_references(documents, references, coverage.clinical_as_of)
    return documents


def _snapshot(activity: dict) -> dict:
    # Presentation is attached after projection. Comparing that derived copy
    # with a fresh clinical activity would mark every untouched card changed.
    return {key: deepcopy(value) for key, value in activity.items()
            if key not in {"history", "patient_display", "patient_item",
                           "arrangement_context", "explanation_ids", "explanation_ids_by_audience", "episode_care"}}


def _safe_history(items: list[dict], withdrawn: set[tuple], cutoff: float) -> list[dict]:
    safe = []
    for item in items:
        snapshot = item.get("activity", {})
        facts = snapshot.get("facts", [])
        # Drop the whole mixed snapshot: its title/status/text may have been
        # selected from a withdrawn record even when other facts still survive.
        if any(tuple(f.get("source_identity", ())) in withdrawn or _timestamp(f.get("received_at")) > cutoff or _timestamp(f.get("authored_at")) > cutoff for f in facts):
            continue
        if _timestamp(item.get("as_of")) > cutoff:
            continue
        safe.append(deepcopy(item))
    return safe


def _planned_future(activity: dict, as_of: str) -> bool:
    planned = activity.get("planned_start")
    if not planned:
        return False
    # A date-only or month-only booking keeps its original precision. It is
    # future when its recorded civil date/month is after the current view date;
    # an appointment later on the same day still belongs to today's stage.
    if len(planned) == 7:
        return planned > as_of[:7]
    if len(planned) >= 10:
        return planned[:10] > as_of[:10]
    return False


def _track_state(track: str, activities: list[dict], as_of: str) -> tuple[str, str]:
    return track_state(activities, as_of)


def _explicit_closure(activity: dict) -> bool:
    return any(explicit_closure_fact(f) for f in activity["facts"])


def _mark_current_assessments(diagnoses: list[dict], source_map: dict[str, SourceEnvelope]) -> None:
    concerns: dict[tuple, list[tuple[dict, float]]] = {}
    for activity in diagnoses:
        activity["assessment_currency"] = "historical"
        for fact in activity["facts"]:
            if fact["fact_type"] != "diagnosis" or fact["is_historical"] or not re.search(r"physician|practitioner|doctor|surgeon|consultant|endocrinologist|medical officer", fact["author_role"], re.I):
                continue
            source = source_map.get(fact["source_key"])
            episode = fact.get("episode_id") or (source.sourcePayload.get("conditionEpisodeId") or source.sourcePayload.get("episodeId") if source else None)
            # Without an explicit episode, a current card does not supersede
            # independently documented assessments in another encounter.
            scope = (tuple(fact["source_identity"][:2]), episode or fact["source_identity"][2])
            key = (scope, activity["track_id"], _diagnostic_concern(fact["activity_name"]))
            concerns.setdefault(key, []).append((activity, _timestamp(fact["authored_at"])))
    for entries in concerns.values():
        latest = max(time for _, time in entries)
        current_ids = sorted({a["id"] for a, time in entries if time == latest})
        for activity, time in entries:
            if time == latest:
                activity["assessment_currency"] = "current"
            elif activity["assessment_currency"] != "current":
                activity["assessment_currency"] = "earlier"
                activity["assessment_superseded_by"] = current_ids
    # A source-qualified diagnosis remains displayable when a role uses a local
    # name the normalizer does not recognize. No later assessment is inferred.
    for activity in diagnoses:
        if activity["assessment_currency"] == "historical" and any(not f["is_historical"] and f["fact_type"] == "diagnosis" for f in activity["facts"]):
            activity["assessment_currency"] = "current"


def _build_next_actions(tracks):
    """新投影和旧发布重整使用同一事实筛选，不按分类猜医嘱终点。"""
    activities = [a for track in tracks for a in track.get("activities", [])]
    next_actions = []
    legacy_closed_tracks = {t["id"]: max((_timestamp(value["time"])
                            for a in t["activities"] for value in a.get("episode_care", {}).get("legacy_closures", [])), default=float("-inf"))
                            for t in tracks if t["status"] == "completed" and not t.get("episode_ids")}
    for activity in activities:
        actionable = [f for f in activity["facts"] if fact_is_current_patient_task(
            f, activity.get("instruction_applicability", {}).get(f.get("fact_id")))
            or fact_is_conditional_patient_task(
                f, activity.get("instruction_applicability", {}).get(f.get("fact_id")))]
        if activity["status"] in _PENDING and actionable:
            for fact in actionable:
                if _covered_preparation_instruction(fact, activity, activities):
                    continue
                if fact["status"] in _TERMINAL or fact["status"] in _ACTUAL:
                    continue
                scoped_state = activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state")
                scope = fact.get("instruction_scope") or {}
                own_scope_applies = (scoped_state == "conditional" and bool(scope)
                                     or scoped_state == "current" and scope.get("kind") in {"ongoing", "time_window"}
                                     and not scope.get("condition"))
                care = activity.get("episode_care", {}).get("facts", {}).get(fact.get("fact_id"), {})
                if care.get("state") == "completed" and not own_scope_applies:
                    # 同次结束记录里的再次联系条件仍可查；旧的、没有
                    # 独立适用范围的行动不借分类不同继续冒充当前护理。
                    same_or_later_condition = (fact.get("status") == "conditional"
                        and _timestamp(fact.get("authored_at")) >= _timestamp(care.get("closed_at")))
                    if not same_or_later_condition:
                        continue
                if (not own_scope_applies and activity["track_id"] in legacy_closed_tracks
                        and _timestamp(fact["authored_at"]) < legacy_closed_tracks[activity["track_id"]]):
                    continue
                if activity.get("planning_fact_id"):
                    if fact["fact_type"] in {"appointment", "order"} and fact["fact_id"] != activity["planning_fact_id"]:
                        continue
                    if fact["fact_type"] == "instruction" and fact["source_key"] != activity.get("planning_source_key"):
                        continue
                derived = temporal_fact_lines(activity, fact, ("current", "conditional"))
                action_text = " ".join(derived) if derived is not None else fact["text"]
                if not action_text:
                    continue
                next_actions.append({"activity_id": activity["id"], "track_id": activity["track_id"], "text": action_text, "scheduled_start": activity["planned_start"], "scheduled_end": activity["planned_end"], "arrival_time": activity["arrival_time"], "status": fact["status"] if activity["display_kind"] == "instructions" else activity["status"], "conditional": scoped_state == "conditional", "source_keys": [fact["source_key"]], "fact_id": fact["fact_id"]})
    unique_actions = {}
    for action in next_actions:
        key = (action["activity_id"], action["text"], action["scheduled_start"], action["arrival_time"], action["conditional"])
        if key in unique_actions:
            retained = unique_actions[key]
            retained["source_keys"] = sorted(set(retained["source_keys"] + action["source_keys"]))
            retained["fact_ids"] = sorted(set(retained.get("fact_ids", [retained["fact_id"]]) + [action["fact_id"]]))
        else:
            unique_actions[key] = action
    return sorted(unique_actions.values(), key=lambda a: (a["scheduled_start"] or "~", a["track_id"], a["activity_id"], a["fact_id"]))


def refresh_next_actions(view):
    """只重建派生行动；原事实和医护改写保留在各自的容器中。"""
    view["next_actions"] = _build_next_actions(view.get("tracks", []))
    return view


def build_pathway(patient_id: str, facts: list[BoundFact], sources: list[SourceEnvelope], *, as_of: str, version: int, previous: dict | None = None, issues: list[dict] | None = None, catalog_path: Path | None = None, knowledge_snapshot: dict | None = None, coverage=None, historical_evidence=(), build_audit: bool = True) -> dict:
    """Build a deterministic view from current facts, with optional prior history.

    ``facts`` must contain only the source store's accepted current revisions.
    ``sources`` may additionally contain superseded revisions for key aliases.
    An as-of view also excludes facts not yet authored or received at that point;
    future scheduled appointments remain visible once their source is known.

    ``build_audit=False``仅供只读身份重整使用：调用方保留原发布审计，
    因而不另外生成马上会丢弃的卡片历史、变化对照及旧报告副本。
    正常医疗生成和发布保持默认完整审计。
    """
    result_issues = deepcopy(issues or [])
    lineage, alias_sources, covered_identity_versions = (), (), []
    if coverage is not None:
        if not coverage.complete:
            raise ValueError("The exact published source coverage could not be recovered; the patient pathway is unchanged")
        selected = {fact.fact_id: fact.model_dump(mode="json") for fact in coverage.facts}
        supplied = {fact.fact_id: fact.model_dump(mode="json") for fact in facts}
        if selected != supplied or len(supplied) != len(facts):
            raise ValueError("Projection facts do not match the selected successful source coverage")
        sources = [SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
                   for row in coverage.current_sources]
        # 准确旧成功版本仅可核对预约别名；不放进正文、关系或责任source_map。
        alias_sources = [SourceEnvelope.model_validate({key: row[key] for key in SourceEnvelope.model_fields if key in row})
                         for row in coverage.historical_sources]
        identity_source_map = {source.key: source for source in alias_sources}
        for fact in coverage.historical_appointment_facts:
            if _formal_appointment_identity(fact, identity_source_map):
                covered_identity_versions.append((fact, identity_source_map[fact.source_key]))
        lineage = coverage.lineage
    source_map = {source.key: source for source in sources}
    original_facts = {fact.fact_id: fact for fact in facts}
    cutoff = _timestamp(as_of)
    if cutoff == float("-inf"):
        raise ValueError("as_of must be an ISO date or timestamp")
    visible = []
    for fact in sorted(facts, key=_sort_fact):
        source = source_map.get(fact.source_key)
        if source:
            episode = source.sourcePayload.get("conditionEpisodeId") or source.sourcePayload.get("episodeId")
            if episode is not None:
                fact = fact.model_copy(update={"episode_id": str(episode)})
        effective = source.revisionEffectiveAt if source else None
        if any(_timestamp(value) > cutoff for value in (fact.received_at, fact.authored_at, effective)):
            continue
        actual_time = fact.performed_start or fact.occurred_at
        future_actual = fact.status in _ACTUAL and _timestamp(actual_time) > cutoff
        if not actual_time and _actual_contact(fact):
            # 实际电话缺少独立发生时间时，临床时间仍不能来自未来。
            # 日期记录按芬兰自然日比较，不能补成UTC午夜而误挡当天记录。
            clinical_stamp, view_stamp = unique_instant(fact.clinical_time), unique_instant(as_of)
            if clinical_stamp and view_stamp:
                future_actual = clinical_stamp > view_stamp
            else:
                clinical_day, view_day = local_day(fact.clinical_time), local_day(as_of)
                future_actual = bool(clinical_day and view_day and clinical_day > view_day)
        if future_actual:
            result_issues.append(_issue("future_actual_event", "A source describes future performance as actual; that claim is withheld at this view time.", [fact.source_key]))
            continue
        visible.append(fact)
    if catalog_path is None and knowledge_snapshot is None:
        from .knowledge_publication import load_published_knowledge_snapshot
        knowledge_snapshot = load_published_knowledge_snapshot()
    entries, catalog_version = _load_catalog(catalog_path, snapshot=knowledge_snapshot)
    prior_activities = [a for track in (previous or {}).get("tracks", []) for a in track.get("activities", [])]
    prior_by_id = {a["id"]: a for a in prior_activities}
    source_documents = source_document_metadata(sources, set(source_map), lineage=lineage, alias_sources=alias_sources)
    activities, used = [], set()
    for group, presentation_kind in _compact_presentations(_merge_same_slot_bookings(_group_facts(visible, source_map, result_issues,
            lineage=lineage, alias_sources=alias_sources,
            historical_versions=[*covered_identity_versions,
                                 *_historical_appointment_versions(historical_evidence, as_of, version)])), source_map):
        identifier, aliases = _activity_id(patient_id, group, prior_activities, used, source_map)
        if presentation_kind:
            presentation_alias = "presentation|" + _identity(group[0]) + "|" + group[0].care_track + "|" + group[0].phase + "|" + presentation_kind
            if group[0].episode_id:
                presentation_alias += "|episode-scope|" + group[0].episode_id
            aliases.append(presentation_alias)
            previous_bundle = next((a for a in prior_activities if presentation_alias in a.get("identity_aliases", []) and a["id"] not in used), None)
            identifier = previous_bundle["id"] if previous_bundle else "act-" + sha256((patient_id + "|" + presentation_alias).encode()).hexdigest()[:20]
        if identifier in used:
            # Defensive guard for split groups and presentation bundles. The
            # full alias set makes the fallback deterministic across replay and
            # historical import, while the counter handles a genuine hash clash.
            seed = patient_id + "|" + "|".join(sorted(aliases))
            candidate = "act-" + sha256(seed.encode()).hexdigest()[:20]
            counter = 0
            while candidate in used:
                counter += 1
                candidate = "act-" + sha256((seed + "|" + str(counter)).encode()).hexdigest()[:20]
            identifier = candidate
        used.add(identifier)
        status, controlling = _status(group, source_documents)
        if presentation_kind == "context":
            status = "reported"
        elif presentation_kind == "instructions" and any(f.status == "active" and not f.is_historical for f in group):
            status = "active"
        specific_tracks = {f.care_track for f in group} - {"general"}
        track = next(iter(specific_tracks)) if len(specific_tracks) == 1 else controlling.care_track
        plans = [f for f in group if f.scheduled_start is not None or f.fact_type == "appointment" and f.status in {"booked", "planned", "ordered", "conditional", "cancelled"}]
        authoritative_plans = [f for f in plans if source_map.get(f.source_key) and source_map[f.source_key].sourcePayload.get("recordType") == "HospitalArrangement"]
        plans = authoritative_plans or plans
        plan = max(plans, key=_sort_fact) if plans else None
        # A later booking carries its own precision. A newly unknown end/arrival
        # must not be backfilled from an earlier, differently timed arrangement.
        actual_arrivals = [f for f in group if f.arrival_time and f.status in _ACTUAL and (not plan or _sort_fact(f) >= _sort_fact(plan))]
        arrival = max(actual_arrivals, key=_sort_fact).arrival_time if actual_arrivals else plan.arrival_time if plan else _latest_field(group, "arrival_time")
        activity = {
            "id": identifier, "title": "Recorded findings and background" if presentation_kind == "context" else "Recorded care instructions" if presentation_kind == "instructions" else _stable_activity_name(group, controlling),
            "activity_type": "background" if presentation_kind == "context" else "communication" if presentation_kind == "instructions" else controlling.activity_type, "track_id": track,
            "display_kind": presentation_kind or "activity",
            "concept_keys": sorted({concept for fact in group for concept in fact.concept_keys}),
            "episode_ids": sorted({fact.episode_id for fact in group if fact.episode_id}),
            "patient_title": controlling.patient_title,
            "patient_text": controlling.patient_text,
            "responsible_party": controlling.responsible_party,
            "responsibility_text": controlling.responsibility_text,
            "status": status, "phase": controlling.phase,
            "clinical_time": _latest_field(group, "occurred_at") or _latest_field(group, "performed_start") or controlling.clinical_time,
            "planned_start": plan.scheduled_start if plan else None,
            "planned_end": plan.scheduled_end if plan else None,
            "arrival_time": arrival,
            "planning_fact_id": plan.fact_id if plan else None,
            "planning_source_key": plan.source_key if plan else None,
            "performed_start": _latest_field(group, "performed_start"),
            "performed_end": _latest_field(group, "performed_end"),
            # 来源明确病程可用于内部归组，但不能改写耐久保存的医疗事实。
            "facts": [original_facts[fact.fact_id].model_dump(mode="json") for fact in group],
            "source_keys": sorted({fact.source_key for fact in group}),
            "source_operations": {
                key: source_map[key].operation
                for key in sorted({fact.source_key for fact in group})
                if key in source_map
            },
            "identity_aliases": aliases, "relationships": [], "knowledge": [], "history": [],
            "status_source_keys": [controlling.source_key],
            "text": controlling.text,
        }
        activities.append(activity)

    by_source: dict[str, list[dict]] = {}
    source_identities = {s.key: s.identity.token() for s in sources}
    current_identities = {f.source_identity for f in visible}
    withdrawn_identities = {s.identity.token() for s in sources if s.operation == "retract" and s.identity.token() not in current_identities}
    if coverage is not None:
        withdrawn_identities.update(tuple(ref["source_identity"]) for ref in coverage.withdrawn_refs
                                    if tuple(ref["source_identity"]) not in current_identities)
    for activity in activities:
        identities = {tuple(f["source_identity"]) for f in activity["facts"]}
        if coverage is not None:
            keys = set(activity["source_keys"])
            for fact in activity["facts"]:
                if source := source_map.get(fact["source_key"]):
                    keys.update(_structural_alias_keys(source, lineage))
        else:
            keys = set(activity["source_keys"]) | {key for key, identity in source_identities.items() if identity in identities}
        for key in keys:
            by_source.setdefault(key, []).append(activity)
    for activity in activities:
        for raw in activity["facts"]:
            fact = BoundFact.model_validate(raw)
            for link in _links(fact, source_map):
                relation, target = link.get("relation"), _link_target(link)
                if relation not in _TRANSITION_RELATIONS or not target:
                    continue
                if relation in {"replaces-order", "stops-order"} and fact.fact_type != "order":
                    continue
                candidates = [a for a in by_source.get(target, []) if a["id"] != activity["id"] and a["activity_type"] == activity["activity_type"]]
                if activity["activity_type"] == "medication":
                    candidates = [a for a in candidates if any(f["fact_type"] == "order" for f in a["facts"])]
                # Replacement medication can have a different name, but a source
                # document with several prescriptions requires reconciliation.
                if len(candidates) > 1:
                    name_matches = [a for a in candidates if _normal_name(a["title"]) == _normal_name(activity["title"])]
                    candidates = name_matches if len(name_matches) == 1 else candidates
                if len(candidates) != 1:
                    if len(candidates) > 1:
                        result_issues.append(_issue("ambiguous_transition_target", "An explicit transition points to several actions; no action was stopped automatically.", [fact.source_key, target], relation=relation))
                    continue
                old = candidates[0]
                relationship = {"relation": relation, "activity_id": old["id"], "source_key": fact.source_key}
                if relationship not in activity["relationships"]:
                    activity["relationships"].append(relationship)
                # A conditional successor does not establish implementation and
                # a continuation does not establish completion of its predecessor.
                if relation in {"replaces-order", "stops-order", "closes-plan", "supersedes-plan", "advances-beyond-preparation-context"} and not fact.is_historical and not fact.is_negated:
                    old["status"] = "completed" if relation == "advances-beyond-preparation-context" else "stopped"
                    old["status_source_keys"] = sorted(set(old["status_source_keys"] + [fact.source_key]))

    diagnoses = [a for a in activities if a["activity_type"] == "diagnosis" and any(f["fact_type"] == "diagnosis" for f in a["facts"])]
    _mark_current_assessments(diagnoses, source_map)
    from .knowledge_matching import condition_context
    knowledge_context = condition_context(activities)
    current_documents = source_document_metadata(sources, {f.source_key for f in visible},
                                                  lineage=lineage, alias_sources=alias_sources, coverage=coverage)
    # 专用引用只来自前一份成功整理的事实及已保留的准确引用，不从失败原文补事实。
    previous_facts = [f for track in (previous or {}).get("tracks", [])
                      for activity in track.get("activities", []) for f in activity.get("facts", [])]
    prior_documents = {key: document for key, document in (previous or {}).get("source_documents", {}).items()
                       if any(f.get("source_key") == key and f.get("source_identity") == document.get("source_identity")
                              and f.get("source_revision") == document.get("source_revision") for f in previous_facts)
                       and not any(f.get("source_key") == key and (f.get("source_identity") != document.get("source_identity")
                                   or f.get("source_revision") != document.get("source_revision")) for f in previous_facts)}
    from .scheduling_responsibility import retain_scheduling_references
    retain_scheduling_references(current_documents, prior_documents, as_of)
    annotate_applicability(activities, as_of, current_documents)
    annotate_episode_state(activities, as_of, current_documents)
    for activity in activities:
        activity["knowledge"] = [deepcopy(entries[key]) for key in match_legacy_knowledge(
            activity, entries, knowledge_context) if key in entries]
        if build_audit:
            old = prior_by_id.get(activity["id"])
            if old:
                activity["history"] = deepcopy(old.get("history", []))
                if _snapshot(old) != _snapshot(activity):
                    activity["history"].append({"version": (previous or {}).get("version"), "as_of": (previous or {}).get("as_of"), "activity": _snapshot(old)})
            activity["history"] = _safe_history(activity["history"], withdrawn_identities, cutoff)
    tracks = []
    actual_tracks = {activity["track_id"] for activity in activities}
    ordered_tracks = sorted(actual_tracks - set(_TRACK_TITLES)) + [track for track in _TRACK_TITLES if track in actual_tracks]
    for track in ordered_tracks:
        members = [a for a in activities if a["track_id"] == track]
        if members:
            members.sort(key=lambda a: (a["clinical_time"] or "", a["planned_start"] or "", a["id"]))
            status, phase = _track_state(track, members, as_of)
            titled = [fact for activity in members for fact in activity["facts"] if fact.get("care_track_title")]
            titled.sort(key=lambda fact: (_timestamp(fact.get("authored_at")), fact.get("source_key", "")))
            title = titled[-1]["care_track_title"] if titled else _TRACK_TITLES.get(track, track.replace("-", " ").replace("_", " ").capitalize() + " care")
            tracks.append({"id": track, "title": title, "status": status, "current_stage": phase, "activities": members,
                           "episode_ids": sorted({episode for activity in members for episode in activity.get("episode_ids", [])})})
    next_actions = _build_next_actions(tracks)
    current_by_id = {a["id"]: a for a in activities}
    changes = {
        "added": sorted(set(current_by_id) - set(prior_by_id)) if build_audit else [],
        "updated": sorted(identifier for identifier in set(current_by_id) & set(prior_by_id) if _snapshot(current_by_id[identifier]) != _snapshot(prior_by_id[identifier])) if build_audit else [],
        "removed": sorted(set(prior_by_id) - set(current_by_id)) if build_audit else [],
    }
    # Stable ordering and de-duplication make identical source states reviewable
    # regardless of delivery or caller list ordering.
    unique_issues = {json.dumps(issue, sort_keys=True, ensure_ascii=False): issue for issue in result_issues}
    report_history = retained_report_versions({}, previous) if build_audit else []
    for entry in report_history:
        for key in entry.get("source_keys", []):
            source = source_map.get(key)
            if (not source or list(source.identity.token()) != list(entry.get("identity") or [])
                    or entry.get("revision") and source.revisionId != entry["revision"]
                    or _timestamp(source.authoredAt) > cutoff):
                continue
            entry.setdefault("source_documents", {}).update(source_document_metadata([source], {key}))
            entry["revision"] = source.revisionId
    return {
        "patient_id": patient_id, "version": version, "as_of": as_of,
        "tracks": tracks, "next_actions": next_actions, "changes": changes,
        # Source-only context for report identity and evidence-bound review.
        # Patient facts retain their existing identity; no authored expectations
        # or evaluation metadata enter this map.
        "source_documents": current_documents,
        "report_history": report_history,
        "issues": [unique_issues[key] for key in sorted(unique_issues)],
        "summary": {
            "activity_count": len(activities), "fact_count": len(visible),
            "source_count": len({f.source_key for f in visible}),
            "active_tracks": [t["id"] for t in tracks if t["status"] == "active"],
            "current_diagnoses": [{"activity_id": a["id"], "text": a["text"], "status": a["status"], "source_keys": a["status_source_keys"]} for a in diagnoses if a["assessment_currency"] == "current" and a["status"] in {"confirmed", "suspected", "active"} and any(not f["is_historical"] and not f["is_negated"] for f in a["facts"])],
            "knowledge_catalog_version": catalog_version,
            "projection_version": PROJECTION_VERSION,
        },
    }
