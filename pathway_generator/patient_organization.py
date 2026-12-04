"""Derived reading order, source roles and uncertainty containers.

No clinical facts or statuses are edited here. Grouping is a shared entrance
to the same source revision, never a claim that different orders are one.
"""
from copy import deepcopy
from hashlib import sha256
import re

from .temporal_instructions import unique_instant, local_day
from .medication_questions import decorate_medication_gaps


_REVIEWED_PREPARATION_PARTIES = {
    "action": {"patient"},
    "waiting": {"care_team"},
    "detail": {"patient", "care_team", "caregiver", "unknown"},
    "source_only": {"patient", "care_team", "caregiver", "unknown"},
}


def details(fact):
    return {re.sub(r"[^a-z]", "", row.get("name", "").casefold()): row.get("value") for row in fact.get("details", [])}


def source_role(fact, documents=None):
    source = (documents or {}).get(fact.get("source_key"), {})
    values = details(fact)
    kind = source.get("kind") or values.get("kind") or ""
    status = source.get("status") or values.get("status") or ""
    quote = " ".join(fact.get("evidence_quotes") or [fact.get("text", "")])
    own = fact.get("text", "")
    patient_clause = (fact.get("fact_type") == "instruction" and
                      re.match(r"(?:the patient (?:must|should|was told to|was instructed to)|you (?:must|should)|leave |keep |wear |protect |bring )", own, re.I))
    nursing = bool(re.search(r"(?:^|_)nursing(?:_|$)", kind, re.I))
    staff_clause = bool(re.search(r"(?:community|district|ward) nurses? (?:will|would|must|may|should|can|could|is to|are to|changed|implemented)", own, re.I)
                        or re.search(r"authori[sz](?:ed|es) (?:community|district|ward) nurses? to", own, re.I))
    party = fact.get("responsible_party") or "unknown"
    role = "instruction" if fact.get("fact_type") == "instruction" else "clinical_record"
    explicit_patient = bool(re.match(r"(?:the patient (?:must|should|was told to|was instructed to)|you (?:must|should))", own, re.I))
    reviewed_preparation = (fact.get("fact_type") == "instruction" and
                            party in _REVIEWED_PREPARATION_PARTIES.get(fact.get("patient_use"), set()))
    if reviewed_preparation:
        # 逐句核对过的责任优先于旧的整份文档类型推断。护士换药单里的
        # 患者限制仍由患者遵守；未知、照护者或仅供历史的条款也不借
        # nursing 类型变成护士任务。无明确用途的旧事实保持原推断。
        if party == "care_team" and (nursing or staff_clause):
            role = "implementation_receipt" if status == "implemented" or re.search(r"implementation (?:record|evidence)", own, re.I) else "care_team_plan"
    elif patient_clause and (party not in {"care_team", "caregiver"} or explicit_patient):
        party = "patient"
    elif nursing or staff_clause:
        party = "care_team"
        role = "implementation_receipt" if status == "implemented" or re.search(r"implementation (?:record|evidence)", own, re.I) else "care_team_plan"
    return {"responsible_party": party, "record_role": role, "source_key": fact.get("source_key"),
            "source_revision": fact.get("source_revision"), "evidence_quotes": list(fact.get("evidence_quotes") or []),
            "basis": "reviewed_preparation_clause" if reviewed_preparation else "structured_nursing_order" if nursing else "explicit_source_actor" if staff_clause or patient_clause else "recorded_fact_role"}


def source_position(fact, documents=None):
    content = str(((documents or {}).get(fact.get("source_key"), {}) or {}).get("content") or "")
    positions = [content.find(q) for q in fact.get("evidence_quotes", []) if q and q in content]
    return min(positions) if positions else 10**9


def fact_order(fact, documents=None):
    # Identity-independent tie-breaks preserve reading order after re-import.
    roles = {"appointment": 0, "order": 1, "procedure": 2, "instruction": 3, "communication": 4}
    return (fact.get("authored_at") or "", source_position(fact, documents), roles.get(fact.get("fact_type"), 5),
            fact.get("activity_name") or "", fact.get("text") or "")


def arrangement_key(item):
    value = item.get("scheduled_start") or item.get("planned_start") or ""
    stamp = unique_instant(value)
    # A date is a whole calendar day, not an invented 00:00 appointment.
    day = local_day(value) or value.ljust(10, "9")
    return (day, 0 if stamp else 1, stamp.timestamp() if stamp else float("inf"),
            item.get("patient_title") or item.get("title") or "")


def care_note_schedule(activity, documents=None):
    """A date mentioned in a clinical note is not an extra booking identity."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", activity.get("planned_start") or ""):
        return None
    facts = [f for f in activity.get("facts", []) if f.get("fact_type") == "appointment"]
    if not facts or any(f.get("explicit_id") or details(f).get("arrangementid") for f in facts):
        return None
    sources = [(documents or {}).get(f.get("source_key"), {}) for f in facts]
    for source in sources:
        kind = source.get("kind") or ""
        document_type = source.get("documentType") or ""
        if (not re.search(r"review|clinical|nursing|handover|discharge|progress|consultation|assessment", document_type, re.I)
                or re.search(r"appointment|booking|invitation|confirmation", document_type, re.I)
                or kind in {"appointment", "expected_contact_window", "arrival_window", "admission_window", "procedure"}
                or source.get("arrangementId") or source.get("scheduledStart")):
            return None
    return {"reason": "date_only_clinical_note_without_booking_identity",
            "fact_ids": [f["fact_id"] for f in facts],
            "source_keys": list(dict.fromkeys(f["source_key"] for f in facts)),
            "document_types": list(dict.fromkeys(s["documentType"] for s in sources)),
            "evidence_quotes": list(dict.fromkeys(q for f in facts for q in f.get("evidence_quotes", [])))}


def information_groups(items, activities, documents=None):
    groups = {}
    for item in items:
        ids = item.get("activity_ids") or [item.get("activity_id")]
        wanted = set(item.get("fact_ids") or [])
        facts = [f for identifier in ids for f in activities.get(identifier, {}).get("facts", []) if not wanted or f.get("fact_id") in wanted]
        if facts and all(source_role(f, documents)["responsible_party"] in {"care_team", "caregiver"} for f in facts):
            continue
        origins = {(tuple(f.get("source_identity") or [f.get("source_key")]), f.get("source_revision")) for f in facts}
        token = (item.get("track_id"), tuple(sorted(origins, key=repr)))
        if token not in groups:
            times = [f.get("authored_at") for f in facts if f.get("authored_at")]
            groups[token] = {"group_id": "ig-" + sha256(repr(token).encode()).hexdigest()[:20],
                "patient_title": "Instructions from your care record", "recorded_at": min(times) if times else None,
                "recorded_time_label": "Recorded", "temporal_context": "unclear", "track_id": item.get("track_id"),
                "source_keys": [], "source_revision": next(iter(origins))[1] if len(origins) == 1 else None,
                "items": []}
        group = groups[token]
        group["items"].append(deepcopy(item))
        group["source_keys"] = list(dict.fromkeys(group["source_keys"] + item.get("source_keys", [])))
    for group in groups.values():
        source = next(((documents or {}).get(key, {}) for key in group["source_keys"] if (documents or {}).get(key)), {})
        document_title = source.get("documentType")
        titles = list(dict.fromkeys(item.get("patient_title") or item.get("title") for item in group["items"] if item.get("patient_title") or item.get("title")))
        group["patient_title"] = titles[0] if len(titles) == 1 else document_title or "Instructions from one care record"
        def order(item):
            facts = [f for key in item.get("activity_ids") or [item.get("activity_id")] for f in activities.get(key, {}).get("facts", []) if not item.get("fact_ids") or f.get("fact_id") in item["fact_ids"]]
            return min((fact_order(f, documents) for f in facts), default=("", 10**9, 5, "", ""))
        group["items"].sort(key=order)
    return sorted(groups.values(), key=lambda g: (g.get("recorded_at") or "", g["patient_title"]), reverse=True)


def explicit_plan_parent(facts, candidates, documents=None):
    """Identify a unique physician source named as a plan recap in the source."""
    if not facts:
        return None
    for fact in facts:
        content = str((documents or {}).get(fact.get("source_key"), {}).get("content") or "")
        statements = re.findall(r"(?:the )?(?:message|note|letter) summari[sz]es the (?:physician|doctor|clinician)'s plan:[^\n]*", content, re.I)
        if not any(quote in statement for quote in fact.get("evidence_quotes", []) for statement in statements):
            return None
    encounters = {f.get("encounter_id") for f in facts if f.get("encounter_id")}
    namespaces = {tuple(f.get("source_identity", [])[:2]) for f in facts}
    origins = {(tuple(f.get("source_identity") or [f.get("source_key")]), f.get("source_revision"))
               for f in candidates if f.get("encounter_id") in encounters and tuple(f.get("source_identity", [])[:2]) in namespaces
               and re.search(r"physician|doctor|practitioner", f.get("author_role") or "", re.I)
               and f.get("authored_at", "") < min(x.get("authored_at", "") for x in facts)}
    return next(iter(origins)) if len(origins) == 1 else None


def current_gaps(items, current_items, activities, eligible_fact_ids=(), documents=None):
    gaps = []
    for item in items:
        if not item.get("needs_medication_confirmation"):
            continue
        # The same medicine fact must pass the existing current-task gate.
        # An unrelated current task in one document cannot lend it eligibility.
        if not set(item.get("fact_ids", [])).intersection(eligible_fact_ids):
            continue
        related = [row for row in current_items if set(row.get("fact_ids", [])).intersection(item.get("fact_ids", []))]
        facts = [f for key in item.get("activity_ids") or [item.get("activity_id")] for f in activities.get(key, {}).get("facts", [])
                 if f.get("fact_id") in item.get("fact_ids", [])]
        values = [details(f) for f in facts]
        # 后来的书面说明已明确替代这句用药说明并给出药名剂量时，不再提示“缺药名剂量”。
        if any(_medicine_supplied_later(f, documents) for f in facts):
            continue
        missing = []
        if not any(value.get("medication") or value.get("medicinename") for value in values):
            missing.append("medicine_name")
        if not any(value.get("dose") or value.get("dosage") or value.get("doserouteandfrequency") for value in values):
            missing.append("dose")
        if not missing:
            continue
        token = (tuple(item.get("source_keys", [])), tuple(item.get("fact_ids", [])), tuple(missing))
        missing_text = "a medicine name or dose" if len(missing) == 2 else "a dose" if missing == ["dose"] else "a medicine name"
        gaps.append({"id": "gap-" + sha256(repr(token).encode()).hexdigest()[:20],
                     "patient_title": "Medicine details need checking",
                     "patient_text": f"This record does not give {missing_text}. If you do not remember the instructions, ask a nurse before using a medicine.",
                     "missing_fields": missing, "related_current_activity_ids": list(dict.fromkeys([item.get("activity_id"), *(row.get("activity_id") for row in related)])),
                     "fact_ids": list(item.get("fact_ids", [])), "source_keys": list(item.get("source_keys", [])),
                     "activity_id": item.get("activity_id")})
    # A source that explicitly recaps a unique physician plan can share its
    # confirmation entrance. No shared day, disease or phrase proves this.
    merged = []
    for gap in gaps:
        facts = [f for a in activities.values() for f in a.get("facts", []) if f.get("fact_id") in gap["fact_ids"]]
        earlier = [f for a in activities.values() for f in a.get("facts", []) if any(f.get("fact_id") in g["fact_ids"] for g in gaps)]
        parent = explicit_plan_parent(facts, earlier, documents)
        target = next((g for g in merged if g["missing_fields"] == gap["missing_fields"] and parent
                       and any((tuple(f.get("source_identity") or [f.get("source_key")]), f.get("source_revision")) == parent
                               for f in earlier if f.get("fact_id") in g["fact_ids"])), None)
        if target:
            for key in ("fact_ids", "source_keys", "related_current_activity_ids"):
                target[key] = list(dict.fromkeys(target[key] + gap[key]))
        else:
            merged.append(gap)
    return decorate_medication_gaps(merged, activities, documents)


def _medicine_supplied_later(fact, documents):
    """同一发布快照中，另一份来源以 replaces-instruction 明确替代这条说明里关于药物的那一句。

    只认准确的来源身份、版本和被替代原句；这说明缺的药名和剂量已由后来的书面说明给出，
    不改变这条事实里其它行动（休息、喝水等）的状态。
    """
    identity = list(fact.get("source_identity") or [])
    texts = [fact.get("text") or "", *fact.get("evidence_quotes", [])]
    for document in (documents or {}).values():
        for link in document.get("links") or []:
            if (link.get("relation") == "replaces-instruction" and link.get("replacementQuote")
                    and [link.get("targetSystemId"), link.get("targetSourcePatientId"), link.get("targetRecordId")] == identity
                    and link.get("revisionId") == fact.get("source_revision")
                    and link.get("targetText") and any(link["targetText"] in text for text in texts)):
                return True
    return False


def unresolved_medication_gaps(items, activities, documents=None):
    """Expose an explicit incomplete medicine note without making it current."""
    gaps, seen = [], set()
    for item in items:
        wanted = set(item.get("fact_ids", []))
        for key in item.get("activity_ids") or [item.get("activity_id")]:
            activity = activities.get(key, {})
            for fact in sorted(activity.get("facts", []), key=fact_order):
                identifier = fact.get("fact_id")
                scope = fact.get("instruction_scope") or {}
                applicability = activity.get("instruction_applicability", {}).get(identifier, {})
                role = activity.get("record_roles", {}).get(identifier, {})
                if (not identifier or identifier in seen or identifier not in wanted
                        or scope.get("kind") != "unknown" or applicability.get("state") != "unknown"
                        or fact.get("is_historical") or fact.get("is_negated")
                        or fact.get("status") in {"completed", "performed", "final", "stopped", "cancelled", "refuted", "entered-in-error"}
                        or role.get("responsible_party", fact.get("responsible_party")) in {"care_team", "caregiver"}):
                    continue
                text = " ".join([fact.get("text", ""), *fact.get("evidence_quotes", [])])
                absent = set()
                if re.search(r"\bno (?:specific )?(?:medicine|medication|product|drug)(?: name)? (?:or|and) dose (?:is |was |are |were )?(?:recorded|documented|provided|listed)\b", text, re.I):
                    absent.update(("medicine_name", "dose"))
                if re.search(r"\b(?:medicine|medication|product|drug) name (?:is |was )?not (?:recorded|documented|provided|listed)\b", text, re.I):
                    absent.add("medicine_name")
                if re.search(r"\b(?:no (?:specific )?dose (?:is |was )?(?:recorded|documented|provided|listed)|dose (?:is |was )?not (?:recorded|documented|provided|listed))\b", text, re.I):
                    absent.add("dose")
                values = details(fact)
                if values.get("medication") or values.get("medicinename"):
                    absent.discard("medicine_name")
                if values.get("dose") or values.get("dosage") or values.get("doserouteandfrequency"):
                    absent.discard("dose")
                if not absent or _medicine_supplied_later(fact, documents):
                    continue
                missing = [field for field in ("medicine_name", "dose") if field in absent]
                missing_text = "a medicine name or dose" if len(missing) == 2 else "a dose" if missing == ["dose"] else "a medicine name"
                token = (identifier, fact.get("source_revision"), tuple(missing))
                gaps.append({"id": "uncertain-gap-" + sha256(repr(token).encode()).hexdigest()[:20],
                    "patient_title": "Medicine note needs checking",
                    "patient_text": f"This note does not give {missing_text}. It is also unclear when these instructions apply. Ask a nurse to explain this note.",
                    "missing_fields": missing, "scope": "unknown", "temporal_context": "unclear",
                    "applicability": {"state": "unknown", "reason": applicability.get("reason") or "recorded_scope_uncertain"},
                    "patient_action": False, "responsibility_label": None, "activity_id": key,
                    "related_activity_ids": [key], "fact_ids": [identifier], "source_keys": [fact["source_key"]],
                    "source_revision": fact.get("source_revision"), "recorded_at": fact.get("authored_at"),
                    "recorded_time_label": "Recorded", "evidence_quotes": list(fact.get("evidence_quotes", []))})
                seen.add(identifier)
    return decorate_medication_gaps(gaps, activities, documents)


def preparation_binding(fact, activities):
    if (fact.get("instruction_scope") or {}).get("kind") != "event":
        return None
    reference = (fact.get("instruction_scope") or {}).get("reference_id")
    quotes = [q for q in fact.get("evidence_quotes", []) if isinstance(q, str) and len(q) >= 40]
    candidates = {}
    for activity in activities.values():
        for parent in activity.get("facts", []):
            values = details(parent)
            if not values.get("arrangementid") or not values.get("preparation"):
                continue
            if reference and reference != values["arrangementid"]:
                continue
            if not any(q in values["preparation"] for q in quotes):
                continue
            if any(fact.get(key) and parent.get(key) and fact[key] != parent[key] for key in ("encounter_id", "episode_id")):
                continue
            identity = tuple(parent.get("source_identity") or [parent.get("source_key")])
            candidates[(identity, values["arrangementid"])] = parent
    return next(iter(candidates)) if len(candidates) == 1 else None
