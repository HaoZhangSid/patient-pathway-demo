"""Report identity and evidence-bound review, separate from care grouping.

An encounter, care track, or nearby time is never a report identifier.  Messages
and clinical recaps keep their own source facts and clocks when linked to a
report.  Missing evidence of discussion is not evidence that it did not happen.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
import re
from zoneinfo import ZoneInfo


_RESULT = {"performed", "final", "completed", "reported", "confirmed"}
_ACTUAL = {"performed", "final", "completed"}
_REPORT_RELATIONS = {"about-report", "reviews-report", "discusses-report",
                     "explains-report", "recaps-report", "results-of-report"}
_METHOD_WORDS = {"rna", "pcr", "test", "testing", "result", "results", "report",
                 "laboratory", "lab", "assessment", "analysis", "the", "of", "for"}
_FILLER = {"the", "a", "an", "is", "are", "was", "were", "has", "been", "in", "from",
           "your", "sample", "specimen", "laboratory", "lab", "pcr", "rna", "test",
           "report", "reports", "result", "results", "message", "states", "says", "that",
           "reported", "detected", "not", "found", "negative", "positive", "no", "with"}


def retained_report_versions(view: dict, previous: dict | None = None) -> list[dict]:
    """Retain accepted report facts when activity identifiers change on revision.

    Only saved snapshots and their recorded before sides are read. No source
    fixture, expected pathway, model call, or pending future state is consulted.
    """
    collected = {}
    for snapshot in [previous or {}, view]:
        for entry in snapshot.get("report_history", []):
            token = json.dumps([entry.get("identity"), entry.get("revision"), entry.get("source_keys")], sort_keys=True)
            collected[token] = deepcopy(entry)
        metas = snapshot.get("source_documents", {})
        rows = []
        for track in snapshot.get("tracks", []):
            for activity in track.get("activities", []):
                rows.append(activity)
                rows.extend(h.get("activity", {}) for h in activity.get("history", []))
        update = snapshot.get("last_update") or {}
        update = update.get("patient_delta", update)
        rows.extend(row["previous"] for row in update.get("change_details", []) if row.get("previous"))
        grouped = defaultdict(list)
        for activity in rows:
            for fact in activity.get("facts", []):
                if (fact.get("fact_type") == "result" and fact.get("source_identity") and fact.get("source_key")
                        and fact.get("status") in _RESULT
                        and (fact.get("activity_type") or activity.get("activity_type")) == "test"):
                    grouped[(json.dumps(fact["source_identity"]), fact.get("source_revision"), fact["source_key"])].append((activity, fact))
        for (identity, revision, key), pairs in grouped.items():
            meta = metas.get(key, {})
            if _kind(meta, pairs)[0] != "formal_report":
                continue
            revision = revision or meta.get("source_revision")
            token = json.dumps([json.loads(identity), revision, [key]], sort_keys=True)
            entry = collected.setdefault(token, {"identity": json.loads(identity), "revision": revision,
                                                "source_keys": [key], "source_documents": {key: deepcopy(meta)}, "facts": []})
            existing = {fact.get("fact_id") for fact in entry["facts"]}
            entry["facts"].extend(deepcopy(fact) for _, fact in pairs if fact.get("fact_id") not in existing)
    return [collected[key] for key in sorted(collected)]


def _tokens(value):
    return re.findall(r"[a-z]+|\d+(?:\.\d+)?", str(value).casefold())


def _stamp(value):
    if not value:
        return float("-inf")
    try:
        value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=ZoneInfo("Europe/Helsinki"))
        return value.timestamp()
    except (ValueError, TypeError):
        return float("-inf")


def _time(fact):
    return fact.get("occurred_at") or fact.get("performed_start") or fact.get("clinical_time") or fact.get("authored_at")


def _kind(meta, rows):
    # The source heading is preferable to a mixed activity's title/source list.
    heading = str(meta.get("documentType") or meta.get("recordType") or "")
    if not heading:
        heading = " ".join(d.get("value", "") for _, f in rows for d in f.get("details", [])
                           if re.sub(r"\W", "", d.get("name", "").lower()) in {"documenttype", "documentkind"})
    if not heading:
        heading = " ".join([str(meta.get("key", "")), *(a.get("title", "") for a, _ in rows)])
    if re.search(r"\b(?:message|portal)\b", heading, re.I):
        return "patient_message", "From a secure message"
    if re.search(r"\b(?:review|telephone|consultation|discharge|summary|note|chart)\b", heading, re.I):
        return "clinical_recap", "Care record"
    if re.search(r"\breport\b|\b(?:laboratory|lab|microbiology|radiology|imaging)\b.{0,35}\bresults?\b", heading, re.I):
        imaging = re.search(r"\b(?:mri|radiograph|radiology|imaging|ultrasound|x.ray|ct)\b", heading, re.I)
        return "formal_report", "Imaging report" if imaging else "Laboratory report"
    # Legacy snapshots without a document heading can still identify a final
    # result as a report.  They never inherit another source's record kind.
    if any(f.get("status") == "final" for _, f in rows):
        return "formal_report", "Test report"
    return "recorded_finding", "Care record"


def _subject(fact):
    return frozenset(t for t in _tokens(fact.get("activity_name") or "") if t not in _METHOD_WORDS)


def _meaning(fact):
    text = str(fact.get("text") or "")
    negative = bool(fact.get("is_negated")) or bool(re.search(r"\bnot\s+(?:detected|found)|\bnegative\b|\bno\b|\bwithout\b|\babsent\b", text, re.I))
    # Units and all numeric values stay in the signature.  Name overlap alone
    # cannot relate opposite results or different measurements.
    words = frozenset(t for t in _tokens(text) if t not in _FILLER)
    quantities = tuple(re.findall(r"(?:[<>]=?|[≤≥=])?\s*\d+(?:\.\d+)?(?:\s*(?:mg|mmol|mm|cm|g|ml|l|%)(?:\s*/\s*[a-z]+)?)?", text.casefold()))
    return negative, words, quantities


def _same_result(left, right):
    ls, rs = _subject(left), _subject(right)
    if not ls or ls != rs:
        return False
    ln, lw, lq = _meaning(left)
    rn, rw, rq = _meaning(right)
    return ln == rn and bool(lw) and lw == rw and lq == rq


def _complete_result_match(source, report):
    left, right = source["result_facts"], report["result_facts"]
    return bool(left and right) and all(any(_same_result(l, r) for r in right) for l in left) \
        and all(any(_same_result(l, r) for l in left) for r in right)


def _partial_result_match(source, report):
    return bool(source["result_facts"]) and all(any(_same_result(l, r) for r in report["result_facts"])
                                                for l in source["result_facts"])


def _episodes(group):
    return {f.get("episode_id") for _, f in group["rows"] if f.get("episode_id")} | {
        value for value in [group["meta"].get("conditionEpisodeId"), group["meta"].get("episodeId")] if value}


def _compatible(source, report):
    left, right = _episodes(source), _episodes(report)
    if left and right and not left.intersection(right):
        return False
    # Content matching without references must have a known shared episode.
    return bool(left and right and left.intersection(right))


def _links(group):
    return [*group["meta"].get("links", []), *(link for _, f in group["rows"] for link in f.get("source_links", []))]


def _explicit_match(source, report):
    targets = set(report["source_keys"]) | set(report["identifiers"]) | {report["report_id"]}
    matched = []
    for link in _links(source):
        if link.get("relation") not in _REPORT_RELATIONS:
            continue
        target = link.get("recordKey") or link.get("sourceKey") or link.get("targetKey") or link.get("reportId")
        revision = link.get("revisionId") or link.get("reportRevision") or link.get("sourceRevision")
        if target in targets and (not revision or revision == report["revision"]):
            matched.append(link)
    if not matched:
        return False
    left, right = _episodes(source), _episodes(report)
    if left and right and not left.intersection(right):
        return False
    # An explicit target cannot excuse a contradictory stated finding.
    for fact in source["result_facts"]:
        same_subject = [r for r in report["result_facts"] if _subject(fact) and _subject(fact) == _subject(r)]
        if same_subject and not any(_same_result(fact, r) for r in same_subject):
            return False
    # Corrected versions require a revision target or complete current content.
    if report["corrected"] and not any(link.get("revisionId") or link.get("reportRevision") or link.get("sourceRevision") for link in matched):
        return _complete_result_match(source, report)
    return True


def _report_subject_rows(group, report):
    episodes = _episodes(report)
    return [(a, f) for a, f in group["rows"] if not f.get("is_historical")
            and (not episodes or not f.get("episode_id") or f["episode_id"] in episodes)]


def _negative_statement(text):
    return bool(re.search(r"\b(?:not|never|no|without|did not|not yet)\b.{0,35}\b(?:explain|explained|discuss|discussed|review|reviewed|booked|arranged|scheduled)\b|\b(?:explanation|discussion|review)\b.{0,25}\b(?:not|no|pending)\b", text, re.I))


def _statement_subject_fact_ids(text, report):
    """Reject a statement that explicitly names some different report.

    This is an exclusion check, not a similarity score: generic 'this report'
    still requires the separate source/reference association established above.
    """
    names = []
    for sentence in re.split(r"[.;\n]", text):
        names += re.findall(r"\b(?:explained|discussed|reviewed)\s+(.*?)\b(?:reports?|results?)\b", sentence, re.I)
        names += re.findall(r"^\s*(.*?)\b(?:reports?|results?)\b\s+(?:was|were|has|have|is|are)\b", sentence, re.I)
        names += re.findall(r"\b(?:reports?|results?)\b\s+(?:of|from|for)\s+(.*?)(?:\s+(?:with|to)\s+|$)", sentence, re.I)
    neutral = {"the", "this", "these", "your", "a", "an", "all", "current", "corrected", "test", "laboratory", "final"}
    named = [set(_tokens(name)) - neutral for name in names if set(_tokens(name)) - neutral]
    if not named:
        return None
    matched = set()
    for name in named:
        matches = {f["fact_id"] for f in report["result_facts"] if f.get("fact_id")
                   and name <= set(_tokens(f.get("activity_name", "") + " " + f.get("text", "")))}
        if not matches:
            return set()
        matched.update(matches)
    return matched


def _statement_subject_matches(text, report):
    subjects = _statement_subject_fact_ids(text, report)
    return subjects is None or bool(subjects)


def _fact_report_reference(activity, fact, report):
    return _explicit_match({"rows": [(activity, fact)], "meta": {}, "result_facts": [],
                            "source_keys": [fact.get("source_key")]}, report)


def _performer_role(rows):
    roles = []
    for _, fact in rows:
        explicit = fact.get("performer_role") or fact.get("performing_role") or fact.get("responsible_role")
        explicit = explicit or next((d.get("value") for d in fact.get("details", []) if re.sub(r"\W", "", d.get("name", "").lower())
                                    in {"performerrole", "performingrole", "discussionperformer", "reviewerrole"}), None)
        if explicit:
            roles.append(explicit)
            continue
        text = " ".join([fact.get("text", ""), *fact.get("evidence_quotes", [])])
        matches = re.findall(r"\b(nurse|physician|doctor|clinician|radiologist|care team)\b.{0,25}\b(?:reviewed|explained|discussed)\b|\b(?:reviewed|explained|discussed)\b.{0,80}\bby (?:the |a )?(nurse|physician|doctor|clinician|radiologist|care team)\b", text, re.I)
        roles.extend((left or right).lower() for left, right in matches)
    values = set(roles)
    return next(iter(values)) if len(values) == 1 else None


def _review_boundary(report):
    authored = report["meta"].get("authored_at") or max((f.get("authored_at") or "" for f in report["result_facts"]), default="")
    return max(_stamp(report["time"]), _stamp(authored) if report["corrected"] else float("-inf"))


def _evidence(group, report, *, states=None, rows=None, role_fallback=None):
    rows = _report_subject_rows(group, report) if rows is None else rows
    rows = [(a, f) for a, f in rows if states is None or f.get("status") in states]
    return {"activity_id": next((a["id"] for a, f in rows if f.get("fact_type") == "communication"),
                                rows[0][0].get("id") if rows else None),
            "fact_ids": sorted({f["fact_id"] for _, f in rows if f.get("fact_id")}),
            "source_keys": group["source_keys"], "report_id": report["report_id"],
            "report_revision": report["revision"],
            "subject_fact_ids": sorted(f["fact_id"] for f in report["result_facts"] if f.get("fact_id")),
            "evidence_fact_ids": sorted({f["fact_id"] for _, f in rows if f.get("fact_id")}),
            "evidence_quotes": list(dict.fromkeys(q for _, f in rows for q in f.get("evidence_quotes", []))),
            "recorded_at": group["meta"].get("authored_at") or group["time"],
            "occurred_at": max((_time(f) or "" for _, f in rows), default=None),
            "recorded_by_role": group["meta"].get("author_role") or next((f.get("author_role") for _, f in rows if f.get("author_role")), None),
            "responsible_role": _performer_role(rows) or role_fallback}


def _role_label(role):
    if re.search(r"physician|doctor|practitioner|surgeon|consultant|endocrinologist", role or "", re.I):
        return "Your doctor"
    if re.search(r"nurse", role or "", re.I):
        return "Your nurse"
    return "Your care team"


def _source_groups(activities, source_documents):
    by_source = defaultdict(list)
    for activity in activities:
        for original in activity.get("facts", []):
            # Sparse legacy snapshots have activity-only metadata. It is safe
            # to recover a source only when there is exactly one possibility.
            keys = activity.get("source_keys", [])
            key = original.get("source_key") or (keys[0] if len(keys) == 1 else None)
            if not key:
                continue
            fact = dict(original)
            fact["source_key"] = key
            fact.setdefault("activity_name", activity.get("title"))
            if not any(fact.get(k) for k in ("clinical_time", "occurred_at", "performed_start", "authored_at")) and len(keys) <= 1:
                fact["clinical_time"] = activity.get("clinical_time")
            if not fact.get("episode_id") and len(activity.get("episode_ids", [])) == 1 and len(keys) <= 1:
                fact["episode_id"] = activity["episode_ids"][0]
            by_source[key].append((activity, fact))
    groups = {}
    for key, rows in sorted(by_source.items()):
        meta = {"key": key, **(source_documents.get(key) or {})}
        identity = meta.get("source_identity") or next((f.get("source_identity") for _, f in rows if f.get("source_identity")), None) or ["source-key", key]
        revision = meta.get("source_revision") or next((f.get("source_revision") for _, f in rows if f.get("source_revision")), None)
        token = json.dumps([identity, revision], sort_keys=True)
        if token not in groups:
            groups[token] = {"meta": meta, "rows": [], "source_keys": [], "identity": identity, "revision": revision}
        groups[token]["rows"].extend(rows)
        groups[token]["source_keys"].append(key)
    for group in groups.values():
        group["result_facts"] = [f for a, f in group["rows"] if f.get("fact_type") == "result"
                                 and (f.get("activity_type") or a.get("activity_type")) == "test"
                                 and f.get("status") in _RESULT]
        group["kind"], group["label"] = _kind(group["meta"], group["rows"])
        group["time"] = group["meta"].get("clinical_time") or max((_time(f) or "" for _, f in group["rows"]), default="")
    return list(groups.values())


def associate_reports(activities: list[dict], source_documents: dict | None = None,
                      retained_versions: list[dict] | None = None) -> list[dict]:
    """Return report cores and precise associations, without presentation copy.

    ``rows`` and ``result_facts`` are private build inputs. Consumers must remove
    them before emitting JSON; related records never enter those report rows.
    """
    groups = _source_groups(activities, source_documents or {})
    reports = []
    for group in groups:
        if not group["result_facts"]:
            continue
        operations = {group["meta"].get("operation")} | {
            a.get("source_operations", {}).get(f.get("source_key")) for a, f in group["rows"]}
        group["corrected"] = bool(operations.intersection({"correct", "amend"}))
        group["correction_kind"] = "amendment" if "amend" in operations and "correct" not in operations else "correction"
        group["report_id"] = "report-" + sha256(json.dumps(group["identity"], sort_keys=True).encode()).hexdigest()[:20]
        group["identifiers"] = [str(group["meta"][k]) for k in ("reportId", "reportIdentifier") if group["meta"].get(k)]
        reports.append(group)

    formal = [r for r in reports if r["kind"] == "formal_report"]
    earlier_versions = []
    for current in formal:
        seen = set()
        for entry in retained_versions or []:
            if list(entry.get("identity") or []) != list(current["identity"]):
                continue
            if set(entry.get("source_keys", [])) & set(current["source_keys"]):
                continue
            signature = tuple(sorted(f.get("text", "") for f in entry.get("facts", [])))
            if not signature or signature in seen:
                continue
            seen.add(signature)
            facts = deepcopy(entry["facts"])
            key = entry["source_keys"][0]
            meta = deepcopy(entry.get("source_documents", {}).get(key, {}))
            # A compact accepted before-snapshot may omit its episode field.
            # The exact same source identity proves the report lineage; use
            # the current report's known episode only to exclude other care.
            if not (meta.get("conditionEpisodeId") or meta.get("episodeId")):
                known_episodes = _episodes(current)
                if len(known_episodes) == 1:
                    meta["conditionEpisodeId"] = next(iter(known_episodes))
            earlier_versions.append({**current, "revision": entry.get("revision"), "source_keys": entry["source_keys"],
                                     "result_facts": facts, "rows": [(a, f) for a, _ in current["rows"][:1] for f in facts],
                                     "meta": meta, "time": meta.get("clinical_time") or current["time"],
                                     "corrected": False, "earlier_revision": True, "current_revision": current["revision"]})
    associations = defaultdict(list)
    linked = set()
    for source in groups:
        if source["kind"] == "formal_report":
            continue
        targets = []
        for report in [*formal, *earlier_versions]:
            if source is report:
                continue
            boundary = _review_boundary(report)
            explicit = _explicit_match(source, report)
            has_reference = any(link.get("relation") in _REPORT_RELATIONS for link in _links(source))
            only_planned = not any(f.get("fact_type") == "communication" and f.get("status") in _ACTUAL for _, f in source["rows"])
            if _stamp(source["time"]) < boundary and not (explicit and only_planned):
                continue
            content_match = _partial_result_match(source, report)
            if explicit or (not has_reference and _compatible(source, report) and content_match
                            and 0 <= _stamp(source["time"]) - _stamp(report["time"]) <= 86400):
                targets.append((report, "explicit_report_reference" if explicit else
                                "unique_complete_result_content" if _complete_result_match(source, report) else "unique_partial_result_content"))
        # No nearest-time guess. Identical repeat tests stay ambiguous.
        if len(targets) == 1:
            report, basis = targets[0]
            current_revision = report.get("current_revision", report["revision"])
            associations[(report["report_id"], current_revision)].append((source, basis, report))
            linked.add(id(source))

    output = []
    for report in reports:
        if id(report) in linked:
            continue
        result_rows = [(a, f) for a, f in report["rows"] if f in report["result_facts"]]
        review = {"state": "not_recorded"}
        discussion = {"state": "not_recorded"}
        result_contact = {"state": "not_recorded"}
        partial_discussions = []
        partial_reviews = []
        related = []
        for source, basis, matched_report in sorted(associations[(report["report_id"], report["revision"])], key=lambda pair: (_stamp(pair[0]["time"]), pair[0]["source_keys"])):
            earlier_revision = bool(matched_report.get("earlier_revision"))
            if earlier_revision:
                ids = sorted({a["id"] for a, _ in source["rows"]})
                comm = next((a for a, f in source["rows"] if f.get("fact_type") == "communication" and f.get("status") in _ACTUAL), None)
                related.append({"message_id": "record-" + sha256(json.dumps(source["identity"], sort_keys=True).encode()).hexdigest()[:20],
                                "source_kind": source["kind"], "source_keys": source["source_keys"],
                                "fact_ids": sorted({f["fact_id"] for _, f in source["rows"] if f.get("fact_id")}),
                                "activity_id": comm.get("id") if comm else ids[0] if len(ids) == 1 else None,
                                "activity_ids": ids, "sent_at": source["time"],
                                "patient_title": "Message about an earlier report" if source["kind"] == "patient_message" else "Care record about an earlier report",
                                "text": " ".join(f.get("text", "") for f in source["result_facts"]),
                                "patient_text": " ".join(dict.fromkeys(f.get("patient_text") or f.get("text", "") for _, f in source["rows"] if f.get("text"))),
                                "related_to_earlier_revision": True, "related_report_revision": matched_report["revision"],
                                "related_report_source_keys": matched_report["source_keys"], "current_report_id": report["report_id"],
                                "text_kind": "result_excerpt", "association_basis": basis})
                continue
            content = str(source["meta"].get("content") or "")
            actual_comms = [(a, f) for a, f in _report_subject_rows(source, report) if f.get("fact_type") == "communication" and f.get("status") in _ACTUAL
                            and not f.get("is_negated") and not f.get("is_historical") and _stamp(_time(f)) >= _review_boundary(report)
                            and not _negative_statement(" ".join([f.get("text", ""), *f.get("evidence_quotes", [])]))
                            and _statement_subject_matches(" ".join([f.get("text", ""), *f.get("evidence_quotes", [])]), report)]
            # A result-review heading or an explicit review statement concerns
            # the matched result facts. Medication/annual reviews do not pass.
            review_comms = [(a, f) for a, f in actual_comms if re.search(r"\b(?:reviewed|reviews).{0,45}\b(?:report|results?)\b|\b(?:report|results?).{0,45}\breviewed\b",
                            " ".join([f.get("text", ""), *f.get("evidence_quotes", [])]), re.I)]
            all_subjects = {f["fact_id"] for f in report["result_facts"] if f.get("fact_id")}
            complete_review_comms = []
            for candidate, communication in review_comms:
                subjects = _statement_subject_fact_ids(" ".join([communication.get("text", ""), *communication.get("evidence_quotes", [])]), report)
                if subjects is None or subjects == all_subjects:
                    complete_review_comms.append((candidate, communication))
                elif subjects:
                    partial_reviews.append({"state": "recorded", **_evidence(source, report, rows=[(candidate, communication)]),
                                            "matched_subject_fact_ids": sorted(subjects), "association_basis": basis})
            review_comms = complete_review_comms
            review_subjects = [(a, f) for a, f in _report_subject_rows(source, report) if f in source["result_facts"]
                               and _stamp(_time(f)) >= _review_boundary(report)]
            review_paragraph = next((line for line in content.splitlines() if re.match(r"\s*Result review\s*:", line, re.I)
                                     and not _negative_statement(line) and _statement_subject_fact_ids(line, report) in (None, all_subjects)), None)
            review_words = bool(review_comms or (review_paragraph and review_subjects))
            covers_subject = not source["result_facts"] or _complete_result_match(source, report)
            if review_words and covers_subject and source["kind"] != "patient_message":
                review = {"state": "recorded", **_evidence(source, report, rows=review_comms or review_subjects,
                          role_fallback=(source["meta"].get("author_role") if review_paragraph and not review_comms else None)), "association_basis": basis}
                if review_paragraph:
                    review["evidence_quotes"] = list(dict.fromkeys([review_paragraph, *review["evidence_quotes"]]))
            # Discussion needs its own explicit statement, not just co-location
            # of a review paragraph and a symptom telephone contact.
            discussion_rows = [(a, f) for a, f in actual_comms if not re.search(
                r"\b(?:not|never|no|without|not yet|did not)\b.{0,35}\b(?:explain|explained|discuss|discussed|review|reviewed)\b|\b(?:explanation|discussion)\b.{0,25}\b(?:not|no|pending)\b",
                " ".join([f.get("text", ""), *f.get("evidence_quotes", [])]), re.I)
                and re.search(r"\b(?:explained|discussed|reviewed).{0,70}\b(?:report|results?)\b.{0,70}\b(?:with|to)\s+(?:the\s+)?(?:patient|you)\b|\b(?:report|results?).{0,50}\b(?:explained|discussed|reviewed).{0,50}\b(?:patient|you)\b",
                              " ".join([f.get("text", ""), *f.get("evidence_quotes", [])]), re.I)]
            discussed = bool(discussion_rows)
            supported_discussions = []
            source_discussion_reference = _explicit_match({**source, "rows": [], "meta": {
                **source["meta"], "links": [link for link in source["meta"].get("links", [])
                                          if link.get("relation") in {"discusses-report", "explains-report"}]}}, report)
            for candidate, communication in discussion_rows:
                subject_text = " ".join([communication.get("text", ""), *communication.get("evidence_quotes", [])])
                subjects = _statement_subject_fact_ids(subject_text, report)
                # A generic sentence about 'the report' needs a precise fact
                # reference or an explicit source-level discussion relationship.
                # Mere result repetition in that source cannot certify it.
                if subjects is None and (_fact_report_reference(candidate, communication, report) or source_discussion_reference):
                    subjects = all_subjects
                if subjects == all_subjects:
                    supported_discussions.append((candidate, communication))
                elif subjects:
                    partial_discussions.append({"state": "recorded", **_evidence(source, report, rows=[(candidate, communication)]),
                                                "matched_subject_fact_ids": sorted(subjects), "association_basis": basis})
            discussion_rows = supported_discussions
            discussed = bool(discussion_rows)
            # Explicitly naming a panel is insufficient to certify unmentioned
            # findings when the same source only discusses one panel member.
            if discussed and covers_subject and source["kind"] != "patient_message":
                discussion = {"state": "recorded", **_evidence(source, report, rows=discussion_rows), "association_basis": basis}
            explicit_call_rows = [(a, f) for a, f in [*review_comms, *discussion_rows]
                                  if re.search(r"\b(?:telephone|phone|results? call)\b", f.get("activity_name", "") + " " + f.get("text", ""), re.I)]
            # A result-review note may separately record that its telephone
            # contact took place (as in the influenza record). Do not take an
            # unrelated education/medicine phone call from the same note.
            call_rows = explicit_call_rows or [(a, f) for a, f in actual_comms if re.search(
                r"^\s*(?:a |the )?(?:telephone|phone|results? call)(?: review| contact)? (?:took place|was completed|was performed|completed)[.!]?\s*$",
                f.get("text", ""), re.I)]
            if call_rows and covers_subject and (review_words or discussed):
                result_contact = {"state": "recorded", **_evidence(source, report, rows=call_rows), "association_basis": basis}
            planned = [(a, f) for a, f in _report_subject_rows(source, report) if f.get("fact_type") in {"appointment", "order"} and f.get("status") in {"planned", "booked"}
                       and not f.get("is_negated") and not _negative_statement(f.get("text", ""))
                       and (not f.get("scheduled_start") or _stamp(f["scheduled_start"]) >= _review_boundary(report))
                       and _statement_subject_matches(f.get("text", ""), report)
                       and re.search(r"results?.*(?:call|review)|(?:call|review).*results?", f.get("activity_name", "") + " " + f.get("text", ""), re.I)]
            if planned and discussion["state"] != "recorded" and result_contact["state"] != "recorded":
                discussion = {"state": "scheduled", **_evidence(source, report, rows=planned), "scheduled_start": planned[0][1].get("scheduled_start"), "association_basis": basis}
            if source["kind"] in {"patient_message", "clinical_recap"} and source["result_facts"]:
                comm_activity = next((a for a, _ in actual_comms), None)
                ids = sorted({a["id"] for a, _ in source["rows"]})
                related.append({"message_id": "record-" + sha256(json.dumps(source["identity"], sort_keys=True).encode()).hexdigest()[:20],
                                "source_kind": source["kind"], "source_keys": source["source_keys"],
                                "fact_ids": sorted({f["fact_id"] for _, f in source["rows"] if f.get("fact_id")}),
                                "subject_fact_ids": sorted({r["fact_id"] for r in report["result_facts"] if r.get("fact_id")
                                                            and any(_same_result(f, r) for f in source["result_facts"])}),
                                "activity_id": comm_activity.get("id") if comm_activity else ids[0] if len(ids) == 1 else None,
                                "activity_ids": ids, "sent_at": source["time"],
                                "patient_title": "Message about your test result" if source["kind"] == "patient_message" else "Result review in your care record",
                                "text": " ".join(f.get("text", "") for f in source["result_facts"]),
                                "patient_text": " ".join(dict.fromkeys(f.get("patient_text") or f.get("text", "") for _, f in source["rows"] if f.get("text"))),
                                "text_kind": "result_excerpt", "association_basis": basis})
        if discussion["state"] == "recorded":
            summary = f"{_role_label(discussion.get('responsible_role'))} discussed this result with you."
        elif review["state"] == "recorded":
            summary = f"{_role_label(review.get('responsible_role'))} reviewed this test result."
            if result_contact["state"] == "recorded":
                summary += " The results call took place."
        elif discussion["state"] == "scheduled":
            summary = "A call to review this result is arranged."
        elif partial_discussions:
            summary = "A discussion is recorded for part of this report. Discussion of the remaining results is not recorded here."
        elif partial_reviews:
            summary = "A clinical review is recorded for part of this report. Review of the remaining results is not recorded here."
        else:
            summary = "Whether this result was discussed with you is not recorded here."
        output.append({**report, "rows": result_rows, "clinical_review": review,
                       "patient_discussion": discussion, "result_contact": result_contact,
                       "partial_discussions": partial_discussions, "partial_reviews": partial_reviews,
                       "related_messages": related, "review_summary_text": summary,
                       "review_status": "discussed" if discussion["state"] == "recorded" else
                           "reviewed" if review["state"] == "recorded" else
                           "awaiting_discussion" if discussion["state"] == "scheduled" else "not_recorded"})
    return output
