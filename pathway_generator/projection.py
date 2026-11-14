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
from .report_association import retained_report_versions
from .knowledge_matching import match_legacy_knowledge
from .instruction_applicability import annotate_applicability, fact_is_current_patient_task, fact_is_conditional_patient_task
from .temporal_instructions import temporal_fact_lines


PROJECTION_VERSION = "2.1.5"

_TRACK_TITLES = {
    "general": "Recorded care",
    "respiratory": "Respiratory care",
    "diabetes": "Diabetes care",
    "foot": "Foot care",
}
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
_DIAGNOSTIC_CONCEPTS = (
    ("influenza", re.compile(r"\binfluenza\b|\bflu\b", re.I)),
    ("type1-diabetes", re.compile(r"\btype\s*1\s+diabetes\b|\binsulin.deficiency\s+diabetes\b", re.I)),
)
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


class _Groups:
    def __init__(self, size: int, facts: list[BoundFact] | None = None):
        self.parent = list(range(size))
        self.episodes = [{fact.episode_id} if fact.episode_id else set() for fact in facts] if facts is not None else [set() for _ in range(size)]

    def root(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i: int, j: int) -> None:
        a, b = sorted((self.root(i), self.root(j)))
        # An unidentified linking fact cannot bridge two explicitly different
        # episodes, even when an order ID or a reused action name looks alike.
        if self.episodes[a] and self.episodes[b] and self.episodes[a] != self.episodes[b]:
            return
        self.parent[b] = a
        self.episodes[a] |= self.episodes[b]


def _group_facts(facts: list[BoundFact], source_map: dict[str, SourceEnvelope], issues: list[dict]) -> list[list[BoundFact]]:
    groups = _Groups(len(facts), facts)
    by_key: dict[str, list[int]] = {}
    # Current revisions may be referenced by an older key. SourceEnvelope entries
    # for that record provide aliases without making the old revision current.
    identity_keys: dict[tuple, set[str]] = {}
    for source in source_map.values():
        identity_keys.setdefault(source.identity.token(), set()).add(source.key)
    for i, fact in enumerate(facts):
        for key in identity_keys.get(fact.source_identity, {fact.source_key}):
            by_key.setdefault(key, []).append(i)

    event_options: dict[tuple, set[str]] = {}
    for fact in facts:
        if _event_time(fact):
            event_options.setdefault((fact.source_identity, _family(fact), _normal_name(fact.activity_name)), set()).add(_event_time(fact))

    for i, a in enumerate(facts):
        for j in range(i):
            b = facts[j]
            if _same_explicit(a, b):
                groups.join(i, j)
                continue
            if a.explicit_id or b.explicit_id or _family(a) != _family(b) or a.care_track != b.care_track:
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
                groups.join(i, j)
            elif anchored and ("T" in event or a.activity_type == "procedure"):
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
        arrangements = {groups.root(j): j for j in matched if facts[j].fact_type in {"appointment", "order"} and (_family(facts[j]) == _family(fact) or fact.fact_type == facts[j].fact_type == "appointment")}
        preferred = {root: j for root, j in arrangements.items() if fact.fact_type == facts[j].fact_type}
        arrangements = preferred or arrangements
        ranked_origins = sorted(arrangements.values(), key=lambda j: (-_origin_score(fact, facts[j]), j))
        chosen = ranked_origins[0] if ranked_origins and (len(ranked_origins) == 1 or _origin_score(fact, facts[ranked_origins[0]]) > _origin_score(fact, facts[ranked_origins[1]])) else None
        if chosen is not None:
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
            groups.join(i, best[0])
            # Distinct typed links can identify the booking and the order it
            # fulfills. A second target under the same relation remains ambiguous.
            for other_relation in {item[2] for item in ranked} - {relation}:
                related = [item for item in ranked if item[2] == other_relation and _name_score(fact, facts[item[0]]) > 0]
                if len(related) == 1 and other_relation in {"fulfills-order", "based-on-order", "report-of", "corroborates-same-arrangement"}:
                    groups.join(i, related[0][0])
        elif names_support and fact.fact_type in {"order", "appointment", "procedure", "result", "administration", "diagnosis"}:
            issues.append(_issue("ambiguous_activity_link", "The source links identify several possible actions or lack matching action details; the actions remain separate.", [fact.source_key, *target_keys], relation=relation, fact_id=fact.fact_id, activity_name=fact.activity_name))

    # Exact appointment times plus a matching recorded purpose can corroborate
    # a notification of the same appointment. Tests without contact semantics,
    # date-only resemblance, and two explicit appointment IDs are excluded.
    for i, fact in enumerate(facts):
        if fact.explicit_id or fact.fact_type != "appointment" or _family(fact) != "contact" or not fact.scheduled_start or "T" not in fact.scheduled_start:
            continue
        candidates = {}
        for j, other in enumerate(facts):
            if groups.root(i) == groups.root(j) or _family(other) != "contact" or other.source_identity[:2] != fact.source_identity[:2]:
                continue
            if other.scheduled_start == fact.scheduled_start and _name_score(fact, other) > 0:
                candidates[groups.root(j)] = j
        if len(candidates) == 1:
            groups.join(i, next(iter(candidates.values())))
        elif len(candidates) > 1:
            issues.append(_issue("ambiguous_activity_match", "Several appointments share this time and purpose; the notification remains separate.", [fact.source_key, *(facts[j].source_key for j in candidates.values())]))

    # A completed named call can be corroborated by its explicitly bounded
    # appointment window. Source context is completion evidence, never a newly
    # invented performed_start/end timestamp.
    for i, fact in enumerate(facts):
        if fact.status not in _ACTUAL or _family(fact) != "contact":
            continue
        candidates = {}
        for j, other in enumerate(facts):
            if groups.root(i) == groups.root(j) or _family(other) != "contact" or other.source_identity[:2] != fact.source_identity[:2]:
                continue
            if not other.scheduled_start or not other.scheduled_end or "T" not in other.scheduled_start or _name_score(fact, other) <= 0:
                continue
            if _timestamp(other.scheduled_start) <= _timestamp(fact.clinical_time) <= _timestamp(other.scheduled_end):
                candidates[groups.root(j)] = j
        if len(candidates) == 1:
            groups.join(i, next(iter(candidates.values())))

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
    # One unambiguous prior card is safe to retain through a correction. Multiple
    # prior cards being consolidated receive the deterministic canonical ID.
    if len(matches) == 1:
        return matches[0]["id"], aliases
    anchor = next((alias for alias in aliases if alias.startswith("explicit|")), next((alias for alias in aliases if alias.startswith("encounter|")), next((alias for alias in aliases if alias.startswith("event|")), aliases[0])))
    return "act-" + sha256((patient_id + "|" + anchor).encode()).hexdigest()[:20], aliases


def _status(group: list[BoundFact]) -> tuple[str, BoundFact]:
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


def source_document_metadata(sources: list[SourceEnvelope], source_keys: set[str]) -> dict:
    """Copy only source metadata for facts visible in a particular snapshot."""
    source_map = {source.key: source for source in sources}
    return {
        key: {
            "key": key, "source_identity": list(source_map[key].identity.token()),
            "source_revision": source_map[key].revisionId,
            "operation": source_map[key].operation,
            "author_role": source_map[key].authorRole,
            "authored_at": source_map[key].authoredAt,
            "clinical_time": source_map[key].clinicalTime,
            "clinical_time_meaning": source_map[key].clinicalTimeMeaning,
            "links": deepcopy(source_map[key].links),
            **{field: deepcopy(source_map[key].sourcePayload[field]) for field in (
                "documentType", "recordType", "encounterId", "conditionEpisodeId", "episodeId",
                "content", "reportId", "reportIdentifier", "specimenId", "orderId",
                "preparation", "scheduledStart", "scheduledEnd", "arrangementId",
                "status", "completionSourceId", "completionQuote", "completionEvidenceClinicalTime", "completionTimeMeaning",
                "kind", "criteriaConfirmed", "implementationEvidenceSourceId", "implementationQuote",
            ) if field in source_map[key].sourcePayload},
        }
        for key in sorted(source_keys) if key in source_map
    }


def _snapshot(activity: dict) -> dict:
    # Presentation is attached after projection. Comparing that derived copy
    # with a fresh clinical activity would mark every untouched card changed.
    return {key: deepcopy(value) for key, value in activity.items()
            if key not in {"history", "patient_display", "patient_item",
                           "explanation_ids", "explanation_ids_by_audience"}}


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
    live = [a for a in activities if a["status"] not in _TERMINAL and any(not f["is_historical"] for f in a["facts"])]
    outcomes = [a for a in activities if _explicit_closure(a)]
    latest_outcome = max(outcomes, key=lambda a: (_timestamp(a["clinical_time"]), a["id"]), default=None)
    # Chronic-care activity survives the closure of an acute foot episode. A
    # symptom, elapsed date, or completed appointment never closes a whole track.
    later_actions = bool(latest_outcome and any(a["status"] in _PENDING - {"conditional"} and any(f["fact_type"] not in {"instruction", "symptom", "context"} for f in a["facts"]) and _timestamp(a["clinical_time"]) > _timestamp(latest_outcome["clinical_time"]) for a in live))
    closed_episodes = {episode for a in outcomes for episode in a.get("episode_ids", [])}
    open_episode = bool(closed_episodes and any(
        set(a.get("episode_ids", [])) - closed_episodes
        and a["status"] in _PENDING and not all(f["is_historical"] for f in a["facts"])
        for a in live))
    complete = bool(latest_outcome and not later_actions and not open_episode)
    context_only = all(a["display_kind"] == "context" or all(f["fact_type"] in {"symptom", "context"} for f in a["facts"]) for a in activities)
    status = "reported" if context_only else "completed" if complete else "active"
    # A future recall must not make an ongoing chronic-care track look as if a
    # new assessment is happening now. Same-day bookings remain in focus so a
    # patient sees today's collection or visit as the current stage.
    immediate = [a for a in live if a["status"] in _PENDING and not _planned_future(a, as_of)]
    current = [a for a in live if not (a["status"] in _PENDING and _planned_future(a, as_of))]
    focus = immediate or current or live or activities
    latest = max(focus, key=lambda a: (_timestamp(a["clinical_time"]), a["clinical_time"] or "", a["id"]))
    return status, "recovery" if status == "completed" else latest["phase"]


def _explicit_closure(activity: dict) -> bool:
    return any(f["fact_type"] in {"outcome", "care_transition"} and f["status"] in {"confirmed", "completed", "stopped", "final"} and not f["is_historical"] and not f["is_negated"] and not re.search(r"\b(?:not|never|no)\b.{0,20}(?:healed|resolved|closed|ended|completed)", f["text"], re.I) and re.search(r"(?:episode|illness).{0,50}(?:resolved|closed|ended|completed|is over)|(?:wound).{0,50}(?:healed|epitheliali[sz]ed)|(?:dressing|nursing service).{0,50}(?:ended|closed|completed)", f["text"], re.I) for f in activity["facts"])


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


def build_pathway(patient_id: str, facts: list[BoundFact], sources: list[SourceEnvelope], *, as_of: str, version: int, previous: dict | None = None, issues: list[dict] | None = None, catalog_path: Path | None = None, knowledge_snapshot: dict | None = None) -> dict:
    """Build a deterministic view from current facts, with optional prior history.

    ``facts`` must contain only the source store's accepted current revisions.
    ``sources`` may additionally contain superseded revisions for key aliases.
    An as-of view also excludes facts not yet authored or received at that point;
    future scheduled appointments remain visible once their source is known.
    """
    result_issues = deepcopy(issues or [])
    source_map = {source.key: source for source in sources}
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
        if fact.status in _ACTUAL and _timestamp(fact.performed_start or fact.occurred_at) > cutoff:
            result_issues.append(_issue("future_actual_event", "A source describes future performance as actual; that claim is withheld at this view time.", [fact.source_key]))
            continue
        visible.append(fact)
    if catalog_path is None and knowledge_snapshot is None:
        from .knowledge_publication import load_published_knowledge_snapshot
        knowledge_snapshot = load_published_knowledge_snapshot()
    entries, catalog_version = _load_catalog(catalog_path, snapshot=knowledge_snapshot)
    prior_activities = [a for track in (previous or {}).get("tracks", []) for a in track.get("activities", [])]
    prior_by_id = {a["id"]: a for a in prior_activities}
    activities, used = [], set()
    for group, presentation_kind in _compact_presentations(_group_facts(visible, source_map, result_issues), source_map):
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
        status, controlling = _status(group)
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
            "id": identifier, "title": "Recorded findings and background" if presentation_kind == "context" else "Recorded care instructions" if presentation_kind == "instructions" else controlling.activity_name,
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
            "facts": [fact.model_dump(mode="json") for fact in group],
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
    for activity in activities:
        identities = {tuple(f["source_identity"]) for f in activity["facts"]}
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
    current_flu = any(a["assessment_currency"] == "current" and a["status"] in {"confirmed", "suspected", "active"} and any(not f["is_negated"] and not f["is_historical"] and re.search(r"\binfluenza\b|\bflu\b", f["activity_name"], re.I) for f in a["facts"]) for a in diagnoses)
    def names_diabetes(text: str) -> bool:
        return bool(re.search(r"\b(?:diabetes|insulin.deficiency)\b", text, re.I))

    diabetic_diagnoses = [a for a in diagnoses if any(names_diabetes(f["activity_name"]) for f in a["facts"])]
    known_diabetes = any(a["status"] in {"confirmed", "active"} for a in diabetic_diagnoses)
    if not diabetic_diagnoses:
        known_diabetes = any(f.fact_type == "context" and not f.is_negated and f.status in {"confirmed", "active", "reported"} and names_diabetes(f.activity_name + " " + f.text) for f in visible)
    annotate_applicability(activities, as_of, source_document_metadata(sources, {f.source_key for f in visible}))
    for activity in activities:
        activity["knowledge"] = [deepcopy(entries[key]) for key in match_legacy_knowledge(
            activity, entries, {"current_flu": current_flu, "known_diabetes": known_diabetes}) if key in entries]
        old = prior_by_id.get(activity["id"])
        if old:
            activity["history"] = deepcopy(old.get("history", []))
            if _snapshot(old) != _snapshot(activity):
                activity["history"].append({"version": (previous or {}).get("version"), "as_of": (previous or {}).get("as_of"), "activity": _snapshot(old)})
        activity["history"] = _safe_history(activity["history"], withdrawn_identities, cutoff)
    tracks = []
    actual_tracks = {activity["track_id"] for activity in activities}
    ordered_tracks = [track for track in _TRACK_TITLES if track in actual_tracks] + sorted(actual_tracks - set(_TRACK_TITLES))
    for track in ordered_tracks:
        members = [a for a in activities if a["track_id"] == track]
        if members:
            members.sort(key=lambda a: (a["clinical_time"] or "", a["planned_start"] or "", a["id"]))
            status, phase = _track_state(track, members, as_of)
            titled = [fact for activity in members for fact in activity["facts"] if fact.get("care_track_title")]
            titled.sort(key=lambda fact: (_timestamp(fact.get("authored_at")), fact.get("source_key", "")))
            title = titled[-1]["care_track_title"] if titled else _TRACK_TITLES.get(track, track.replace("-", " ").replace("_", " ").capitalize())
            tracks.append({"id": track, "title": title, "status": status, "current_stage": phase, "activities": members,
                           "episode_ids": sorted({episode for activity in members for episode in activity.get("episode_ids", [])})})
    next_actions = []
    closed_tracks = {t["id"]: max((_timestamp(f["authored_at"]) for a in t["activities"] if _explicit_closure(a) for f in a["facts"]), default=float("-inf")) for t in tracks if t["status"] == "completed"}
    closed_episodes: dict[str, float] = {}
    closed_episode_tracks: dict[str, set[str]] = {}
    for activity in activities:
        if not _explicit_closure(activity):
            continue
        for f in activity["facts"]:
            src = source_map.get(f["source_key"])
            episode = f.get("episode_id") or (src.sourcePayload.get("conditionEpisodeId") or src.sourcePayload.get("episodeId") if src else None)
            if episode:
                closed_episodes[episode] = max(closed_episodes.get(episode, float("-inf")), _timestamp(f["authored_at"]))
                closed_episode_tracks.setdefault(episode, set()).add(activity["track_id"])
    for activity in activities:
        actionable = [f for f in activity["facts"] if fact_is_current_patient_task(
            f, activity.get("instruction_applicability", {}).get(f.get("fact_id")))
            or (f.get("status") == "conditional"
                or activity.get("instruction_applicability", {}).get(f.get("fact_id"), {}).get("state") == "conditional")
            and fact_is_conditional_patient_task(
                f, activity.get("instruction_applicability", {}).get(f.get("fact_id")))]
        if activity["status"] in _PENDING and actionable:
            for fact in actionable:
                if _covered_preparation_instruction(fact, activity, activities):
                    continue
                if fact["status"] in _TERMINAL or fact["status"] in _ACTUAL:
                    continue
                # An explicit continuing/conditional plan has its own scope.
                # A source written during an acute episode may also contain
                # long-term care; the parent's closure cannot override that
                # source-backed applicability result.
                scoped_state = activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state")
                own_scope_applies = bool(fact.get("instruction_scope")) and scoped_state in {"current", "conditional"}
                if activity["track_id"] in closed_tracks and _timestamp(fact["authored_at"]) < closed_tracks[activity["track_id"]]:
                    continue
                src = source_map.get(fact["source_key"])
                episode = fact.get("episode_id") or (src.sourcePayload.get("conditionEpisodeId") or src.sourcePayload.get("episodeId") if src else None)
                independently_continuing = own_scope_applies and activity["track_id"] not in closed_episode_tracks.get(episode, set())
                if not independently_continuing and episode in closed_episodes and _timestamp(fact["authored_at"]) < closed_episodes[episode]:
                    continue
                if activity["planning_fact_id"]:
                    if fact["fact_type"] in {"appointment", "order"} and fact["fact_id"] != activity["planning_fact_id"]:
                        continue
                    if fact["fact_type"] == "instruction" and fact["source_key"] != activity["planning_source_key"]:
                        continue
                derived = temporal_fact_lines(activity, fact, ("current", "conditional"))
                action_text = " ".join(derived) if derived is not None else fact["text"]
                if not action_text:
                    continue
                next_actions.append({"activity_id": activity["id"], "track_id": activity["track_id"], "text": action_text, "scheduled_start": activity["planned_start"], "scheduled_end": activity["planned_end"], "arrival_time": activity["arrival_time"], "status": fact["status"] if activity["display_kind"] == "instructions" else activity["status"], "conditional": fact["status"] == "conditional" or activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state") == "conditional", "source_keys": [fact["source_key"]], "fact_id": fact["fact_id"]})
    unique_actions = {}
    for action in next_actions:
        key = (action["activity_id"], action["text"], action["scheduled_start"], action["arrival_time"], action["conditional"])
        if key in unique_actions:
            retained = unique_actions[key]
            retained["source_keys"] = sorted(set(retained["source_keys"] + action["source_keys"]))
            retained["fact_ids"] = sorted(set(retained.get("fact_ids", [retained["fact_id"]]) + [action["fact_id"]]))
        else:
            unique_actions[key] = action
    next_actions = sorted(unique_actions.values(), key=lambda a: (a["scheduled_start"] or "~", a["track_id"], a["activity_id"], a["fact_id"]))
    current_by_id = {a["id"]: a for a in activities}
    changes = {
        "added": sorted(set(current_by_id) - set(prior_by_id)),
        "updated": sorted(identifier for identifier in set(current_by_id) & set(prior_by_id) if _snapshot(current_by_id[identifier]) != _snapshot(prior_by_id[identifier])),
        "removed": sorted(set(prior_by_id) - set(current_by_id)),
    }
    # Stable ordering and de-duplication make identical source states reviewable
    # regardless of delivery or caller list ordering.
    unique_issues = {json.dumps(issue, sort_keys=True, ensure_ascii=False): issue for issue in result_issues}
    report_history = retained_report_versions({}, previous)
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
        "source_documents": source_document_metadata(sources, {fact.source_key for fact in visible}),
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
