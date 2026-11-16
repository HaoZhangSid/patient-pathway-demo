"""为已经识别的缺失说明建立询问背景，不扫描处方或推断治疗。"""
from hashlib import sha256
import json
from .patient_copy import patient_title


def decorate_medication_gaps(gaps, activities, documents=None):
    """页面和保存校验共用事实身份；不以整份路径版本使草稿过期。"""
    documents = documents or {}
    for gap in gaps:
        wanted = set(gap.get("fact_ids") or [])
        rows = [(activity, fact) for activity in activities.values()
                for fact in activity.get("facts", []) if fact.get("fact_id") in wanted]
        by_id = {fact["fact_id"]: fact for _, fact in rows}
        tracks = {activity.get("track_id") for activity, _ in rows}
        if not wanted or set(by_id) != wanted or len(tracks) != 1:
            continue
        facts = sorted(by_id.values(), key=lambda fact: (
            fact.get("authored_at") or "", fact.get("source_key") or "", fact["fact_id"]))
        missing = [field for field in ("medicine_name", "dose") if field in gap.get("missing_fields", [])]
        if not missing:
            continue
        versions = [{"source_key": fact.get("source_key"),
                     "source_identity": fact.get("source_identity"),
                     "source_revision": fact.get("source_revision"), "fact_id": fact["fact_id"]}
                    for fact in facts]
        scope = gap.get("scope") or "current"
        # 身份不含活动标题或全局版本；同一活动中的不同说明须分别询问。
        identifier = "medicine-gap-" + sha256(json.dumps(
            [(row["source_identity"], row["fact_id"]) for row in versions],
            sort_keys=True).encode()).hexdigest()[:24]
        evidence = [{key: fact.get(key) for key in (
            "fact_id", "source_key", "source_revision", "source_identity", "text", "details",
            "status", "instruction_scope", "responsible_party", "authored_at", "activity_name")}
                    for fact in facts]
        revision = sha256(json.dumps({"facts": evidence, "missing_fields": missing,
            "scope": scope, "applicability": gap.get("applicability")},
            sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        first = facts[0]
        source = documents.get(first.get("source_key"), {})
        context = {
            "gap_id": identifier, "gap_revision": revision,
            "patient_title": gap.get("patient_title") or "Medicine instructions to check",
            "instruction_title": patient_title(first.get("activity_name") or "Medicine instructions"),
            "record_title": source.get("title") or source.get("documentType") or "Medicine instructions",
            "recorded_at": first.get("authored_at") or gap.get("recorded_at"),
            "missing_fields": missing, "scope": scope, "track_id": next(iter(tracks)),
            "fact_ids": sorted(wanted), "source_keys": sorted({f["source_key"] for f in facts}),
            "source_versions": versions,
        }
        names = "the medicine name or dose" if len(missing) == 2 else "the dose" if missing == ["dose"] else "the medicine name"
        message = f"This note does not give {names}."
        if scope == "unknown":
            message += " It is also unclear whether these instructions apply now."
        gap["question_context"] = context
        gap["question_message"] = message + " Please explain this medicine note to me."
    return gaps
