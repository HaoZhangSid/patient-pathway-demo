"""Match recorded matters to maintained knowledge; never create medical content.

Disease vocabulary, entry identifiers and placement choices live in catalogue
data.  The matcher only applies generic concept, event and source-state rules.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re

from .patient_explanations import load_patient_explanations

MATCHING_VERSION = "concept-matching-1.1"
EXPLANATION_AUDIENCES = ("patient", "caregiver", "professional")
ROOT = Path(__file__).resolve().parents[1]
_EVENT_TYPES = {
    "diagnosis": {"condition"}, "test": {"test"},
    "procedure": {"procedure"}, "medication": {"medication_general"},
    # 通用“照护”场景：在家等待、居家照护等；不限于伤口或康复。
    "care": {"care", "wound_care", "rehabilitation"},
    "communication": {"caregiver", "when_to_contact_service"},
}
_EXCLUDED = {"refuted", "cancelled", "stopped"}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _key(value) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).casefold()).strip("_")


def _keys(value) -> set[str]:
    return {_key(item) for item in _list(value) if isinstance(item, str) and item.strip()}


def _patterns_match(patterns, text: str) -> bool:
    for pattern in _list(patterns):
        if not isinstance(pattern, str):
            continue
        try:
            if re.search(pattern, text, re.I):
                return True
        except re.error:
            # A malformed maintained rule cannot turn into a match-all rule.
            continue
    return False


def _names(activity: dict, fact: dict | None = None) -> str:
    # Deliberately exclude text/details/source IDs. A booking note may mention
    # several other appointments; those are not the subject of this matter.
    fact = fact or {}
    return " ".join(str(value) for value in (
        activity.get("title", ""), fact.get("activity_name", "")) if value)


def _event_types(activity: dict, fact: dict) -> set[str]:
    types = set(_EVENT_TYPES.get(fact.get("activity_type") or activity.get("activity_type"), set()))
    if fact.get("fact_type") == "diagnosis":
        types.add("condition")
    if fact.get("fact_type") == "result":
        types.add("test_result")
    types.update(_list(activity.get("event_types")))
    return types


def activity_concepts(activity: dict, catalog: dict | None = None) -> list[str]:
    """Return vocabulary tags, not inferred diagnoses or treatment decisions."""
    if catalog is None:
        try:
            catalog = load_patient_explanations()
        except (OSError, ValueError):
            return []
    result = _keys(activity.get("concept_keys"))
    facts = _list(activity.get("facts"))
    result.update(key for fact in facts for key in _keys(fact.get("concept_keys")))
    names = " ".join([_names(activity), *(str(fact.get("activity_name", "")) for fact in facts)])
    for concept, aliases in (catalog.get("conceptAliases") or {}).items():
        if _patterns_match(aliases, names):
            result.add(_key(concept))
    return sorted(result)


def _fact_concepts(activity: dict, fact: dict, catalog: dict, fact_count: int) -> set[str]:
    result = _keys(fact.get("concept_keys"))
    if fact_count <= 1:
        result.update(_keys(activity.get("concept_keys")))
    for concept, aliases in (catalog.get("conceptAliases") or {}).items():
        if _patterns_match(aliases, _names(activity, fact)):
            result.add(_key(concept))
    return result


def _matches_rule(activity: dict, fact: dict, entry: dict, rule: dict,
                  catalog: dict, context: dict, fact_count: int) -> bool:
    if not isinstance(rule, dict):
        return False
    if rule.get("activityTypes") and (fact.get("activity_type") or activity.get("activity_type")) not in rule["activityTypes"]:
        return False
    if rule.get("factTypes") and fact.get("fact_type") not in rule["factTypes"]:
        return False
    status = fact.get("status") or activity.get("status")
    if rule.get("statuses") and status not in rule["statuses"]:
        return False
    if status in rule.get("excludeStatuses", []):
        return False
    if rule.get("excludeNegated") and fact.get("is_negated"):
        return False
    if rule.get("excludeHistorical") and fact.get("is_historical"):
        return False
    if "patientAction" in rule and bool(fact.get("patient_action")) is not rule["patientAction"]:
        return False
    if rule.get("trackIds") and activity.get("track_id") not in rule["trackIds"]:
        return False
    if rule.get("phases") and activity.get("phase") not in rule["phases"]:
        return False
    if any(context.get(key) != value for key, value in rule.get("requiresContext", {}).items()):
        return False
    if rule.get("contextConceptsAny") and not _keys(rule["contextConceptsAny"]).intersection(
            _keys(activity.get("context_concept_keys"))):
        return False

    supported = set(_list(entry.get("supportedEventTypes")))
    if supported and not supported.intersection(_event_types(activity, fact)):
        return False

    # A match needs a specific concept/name, or an explicitly authored generic
    # event rule. Merely being a test never selects a particular scan video.
    concepts = _keys(rule.get("conceptsAny", entry.get("conceptKeys", [])))
    has_concept = bool(concepts.intersection(_fact_concepts(activity, fact, catalog, fact_count)))
    has_name = _patterns_match(rule.get("namePatterns"), _names(activity, fact))
    generic_event = rule.get("genericEvent") is True
    specific = has_concept or has_name or generic_event
    if rule.get("namePatternsAll"):
        if not all(_patterns_match([pattern], _names(activity, fact)) for pattern in rule["namePatternsAll"]):
            return False
        specific = True
    if not specific:
        return False
    if _patterns_match(rule.get("excludeNamePatterns"), _names(activity, fact)):
        return False
    return True


def _matches(activity: dict, entry: dict, catalog: dict, context: dict) -> bool:
    matching = entry.get("matching", {})
    if not isinstance(matching, dict):
        return False
    facts = _list(activity.get("facts")) or [{}]
    rules = matching.get("anyOf", [matching])
    if not isinstance(rules, list):
        return False
    for fact in facts:
        # A refuted diagnosis may remain in history, but must not introduce
        # disease education as if it were this patient's current diagnosis.
        if fact.get("fact_type") == "diagnosis" and (
                fact.get("is_negated") or fact.get("status") in _EXCLUDED):
            continue
        if any(_matches_rule(activity, fact, entry, rule, catalog, context, len(facts)) for rule in rules):
            return True
    return False


def _priority(entry: dict) -> tuple:
    matching = entry.get("matching", {})
    priority = matching.get("priority", 100) if isinstance(matching, dict) else 100
    return (priority if isinstance(priority, (int, float)) else 100,
            entry.get("explanationId") or entry.get("knowledgeId") or "")


def match_explanations(activity: dict, catalog: dict | None = None,
                       audience: str = "patient") -> list[str]:
    """Select fixed IDs for one recorded matter; never create fallback prose."""
    if audience not in EXPLANATION_AUDIENCES:
        return []
    if catalog is None:
        try:
            catalog = load_patient_explanations()
        except (OSError, ValueError):
            return []
    matches = []
    language = str(catalog.get("language", "en")).split("-")[0]
    for entry in _list(catalog.get("entries")):
        if entry.get("status", "active") != "active":
            continue
        if audience not in entry.get("audiences", ["patient"]):
            continue
        blocks = entry.get("contentBlocks")
        # Entry audiences describe where a topic may be used. Its actual
        # content blocks can be narrower; do not offer an empty audience tab
        # or silently substitute a different audience's prose.
        if isinstance(blocks, list) and not any(
                audience in block.get("audiences", entry.get("audiences", ["patient"]))
                for block in blocks if isinstance(block, dict)):
            continue
        if str(entry.get("language", catalog.get("language", "en"))).split("-")[0] != language:
            continue
        if entry.get("patientSpecificAdvice", False) is not False:
            continue
        if _matches(activity, entry, catalog, {}):
            matches.append(entry)
    matches.sort(key=_priority)
    limit = (catalog.get("matchingPolicy") or {}).get("maxMatchesPerActivity", 3)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        limit = 3
    return [entry["explanationId"] for entry in matches[:limit] if entry.get("explanationId")]


def match_explanations_by_audience(activity: dict, catalog: dict | None = None) -> dict[str, list[str]]:
    """Return separately selected fixed content; this does not assign care tasks."""
    if catalog is None:
        try:
            catalog = load_patient_explanations()
        except (OSError, ValueError):
            catalog = {"entries": []}
    return {audience: match_explanations(activity, catalog, audience)
            for audience in EXPLANATION_AUDIENCES}


def match_legacy_knowledge(activity: dict, entries: dict,
                           context: dict | None = None) -> list[str]:
    """Apply maintained routing to the older publisher-link catalogue."""
    catalog = {"entries": list(entries.values())}
    matches = [entry for entry in entries.values()
               if entry.get("status") != "retired" and entry.get("publicationState") != "retired"
               and _matches(activity, entry, catalog, context or {})]
    matches.sort(key=_priority)
    # The original link catalogue provides one contextual reading link per
    # activity. Keep that compact presentation while moving routing into data.
    return [matches[0]["knowledgeId"]] if matches else []


def load_condition_concepts(catalog: dict | None = None) -> dict:
    """知识条目适用条件的判断规则来自知识目录数据（conditionConcepts），代码里不写具体疾病。"""
    concepts = (catalog or {}).get("conditionConcepts")
    if isinstance(concepts, dict) and concepts:
        return concepts
    try:
        from .knowledge_publication import load_published_knowledge_snapshot
        concepts = load_published_knowledge_snapshot()["links"].get("conditionConcepts")
    except (OSError, ValueError, RuntimeError, KeyError):
        concepts = None
    if isinstance(concepts, dict) and concepts:
        return concepts
    # 旧的已发布快照没有这段规则时，读维护中的目录文件。
    path = ROOT / "data" / "knowledge" / "catalog-v0.2.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("conditionConcepts") or {}
    except (OSError, ValueError):
        return {}


def load_diagnosis_concepts() -> tuple[tuple[str, "re.Pattern"], ...]:
    """同一问题的不同写法（来自目录数据 diagnosisConcepts），只用于把诊断归到同一条线。"""
    try:
        data = json.loads((ROOT / "data" / "knowledge" / "catalog-v0.2.json").read_text(encoding="utf-8")).get("diagnosisConcepts") or {}
    except (OSError, ValueError):
        data = {}
    concepts = []
    for key, pattern in data.items():
        if key == "description" or not isinstance(pattern, str):
            continue
        try:
            concepts.append((key, re.compile(pattern, re.I)))
        except re.error:
            continue
    return tuple(concepts)


def condition_context(activities: list[dict], concepts: dict | None = None) -> dict:
    """按目录规则判断患者当前是否有某种情况；只读已整理的诊断和病史，不做新诊断。"""
    concepts = load_condition_concepts() if concepts is None else concepts
    diagnoses = [activity for activity in activities if activity.get("activity_type") == "diagnosis"
                 and any(fact.get("fact_type") == "diagnosis" for fact in activity.get("facts", []))]
    context = {}
    for key, rule in concepts.items():
        try:
            pattern = re.compile(rule["pattern"], re.I)
        except (KeyError, TypeError, re.error):
            context[key] = False
            continue
        statuses = set(rule.get("statuses") or ["confirmed", "active"])
        named = [activity for activity in diagnoses if any(
            not fact.get("is_negated") and not fact.get("is_historical") and pattern.search(fact.get("activity_name") or "")
            for fact in activity.get("facts", []))]
        value = any(activity.get("status") in statuses
                    and (not rule.get("currentAssessmentOnly") or activity.get("assessment_currency") == "current")
                    for activity in named)
        if not named and rule.get("contextFactsWhenNoDiagnosis"):
            value = any(fact.get("fact_type") == "context" and not fact.get("is_negated")
                        and fact.get("status") in {"confirmed", "active", "reported"}
                        and pattern.search(f"{fact.get('activity_name', '')} {fact.get('text', '')}")
                        for activity in activities for fact in activity.get("facts", []))
        context[key] = value
    return context


def legacy_knowledge_context(view: dict) -> dict:
    """Read only already-projected facts to preserve existing link routing."""
    activities = [activity for track in view.get("tracks", []) for activity in track.get("activities", [])]
    return condition_context(activities)


def rematch_legacy_knowledge(activity: dict, context: dict | None = None,
                            snapshot: dict | None = None) -> list[dict]:
    """Return current formal-link entries for an already projected activity."""
    if snapshot is None:
        from .projection import _load_catalog
        entries, _ = _load_catalog(None)
    else:
        catalog = snapshot["links"]
        sources = {source["sourceId"]: source for source in catalog.get("sources", [])}
        entries = {entry["knowledgeId"]: {**entry, "source": sources[entry["sourceId"]],
                    "catalogId": catalog["catalogId"], "catalogVersion": snapshot["snapshot_id"]}
                   for entry in catalog.get("entries", []) if entry.get("sourceId") in sources}
    return [entries[key] for key in match_legacy_knowledge(activity, entries, context or {}) if key in entries]


def knowledge_signature() -> str:
    """Include maintained routing and media metadata in generation identity."""
    digest = sha256(MATCHING_VERSION.encode())
    try:
        from .knowledge_publication import load_published_knowledge_snapshot
        snapshot = load_published_knowledge_snapshot()
        digest.update(snapshot["snapshot_id"].encode())
        digest.update(json.dumps((snapshot["explanations"], snapshot["links"]), ensure_ascii=False, sort_keys=True).encode())
    except (OSError, ValueError, RuntimeError):
        for name in ("catalog-v0.2.json", "patient-explanations-v1.json"):
            path = ROOT / "data" / "knowledge" / name
            digest.update(path.read_bytes() if path.exists() else name.encode())
    return digest.hexdigest()
