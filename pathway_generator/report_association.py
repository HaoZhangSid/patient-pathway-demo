"""Report identity and evidence-bound review, separate from care grouping.

An encounter, care track, or nearby time is never a report identifier.  Messages
and clinical recaps keep their own source facts and clocks when linked to a
report.  Missing evidence of discussion is not evidence that it did not happen.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime
from hashlib import sha256
import json
import re
from functools import lru_cache
from zoneinfo import ZoneInfo
from .report_events import source_events, _same_statement_events
from .report_event_identity import canonical_report_events
from .patient_copy import patient_text as patient_wording
from .temporal_instructions import local_day
from .source_coverage import fact_digest


REPORT_ASSOCIATION_VERSION = "report-association-2.8"


_RESULT = {"performed", "final", "completed", "reported", "confirmed"}
_ACTUAL = {"performed", "final", "completed"}
_REPORT_RELATIONS = {"about-report", "reviews-report", "discusses-report",
                     "explains-report", "recaps-report", "results-of-report", "based-on-report"}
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
    collected, blocked, blocked_sources = {}, {}, {}

    def merge_entry(token, incoming):
        existing = collected.setdefault(token, {**deepcopy(incoming), "facts": []})
        metadata = existing.setdefault("source_documents", {})
        rejected_sources = blocked_sources.setdefault(token, set())
        rejected_sources.update(incoming.get("conflicted_source_keys", []))

        def complete_meta(meta):
            return (bool(meta.get("source_revision")) and len(meta.get("source_identity") or []) == 3
                    and bool(meta.get("content")))

        for key, meta in incoming.get("source_documents", {}).items():
            if key in rejected_sources:
                metadata[key] = {}
                continue
            old_meta = metadata.get(key) or {}
            if complete_meta(meta) and (meta.get("source_revision") != existing.get("revision")
                    or meta.get("source_identity") != existing.get("identity")):
                rejected_sources.add(key)
                metadata[key] = {}
                continue
            # 这三项是读取时派生的附加信息，不是原来源的临床元数据。
            derived = {"metadata_version", "record_aliases", "scheduling_references"}
            if (complete_meta(old_meta) and complete_meta(meta)
                    and any(old_meta[field] != meta[field] for field in (set(old_meta) & set(meta)) - derived)):
                rejected_sources.add(key)
                metadata[key] = {}
            elif complete_meta(meta) and not complete_meta(old_meta):
                metadata[key] = deepcopy(meta)
            elif complete_meta(meta) and complete_meta(old_meta):
                metadata[key] = {**deepcopy(old_meta), **deepcopy(meta)}
            elif not old_meta:
                metadata[key] = deepcopy(meta)

        def bound(fact):
            meta = metadata.get(fact.get("source_key")) or {}
            return (fact.get("source_revision") == existing.get("revision") == meta.get("source_revision")
                    and list(fact.get("source_identity") or []) == existing.get("identity") == meta.get("source_identity")
                    and bool(fact.get("source_revision"))
                    and any(quote and quote in meta.get("content", "") for quote in fact.get("evidence_quotes", [])))

        facts = {fact.get("fact_id"): fact for fact in existing["facts"]
                 if fact.get("source_key") not in rejected_sources}
        rejected = blocked.setdefault(token, set())
        rejected.update(incoming.get("conflicted_fact_ids", []))
        facts = {key: fact for key, fact in facts.items() if key not in rejected}
        for fact in incoming.get("facts", []):
            identifier = fact.get("fact_id")
            if not identifier or identifier in rejected or fact.get("source_key") in rejected_sources:
                continue
            old = facts.get(identifier)
            if old is None or bound(fact) and not bound(old):
                facts[identifier] = deepcopy(fact)
            elif bound(old) and bound(fact) and fact_digest(old) != fact_digest(fact):
                # 两份完整来源绑定事实互相冲突时不选其一；薄比较摘要也
                # 不能覆盖完整已发布事实里的版本、引用和就诊身份。
                facts.pop(identifier, None)
                rejected.add(identifier)
        existing["facts"] = list(facts.values())
        if rejected_sources:
            existing["conflicted_source_keys"] = sorted(rejected_sources)
        if rejected:
            existing["conflicted_fact_ids"] = sorted(rejected)

    for snapshot in [previous or {}, view]:
        for entry in snapshot.get("report_history", []):
            token = json.dumps([entry.get("identity"), entry.get("revision"), entry.get("source_keys")], sort_keys=True)
            merge_entry(token, entry)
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
            merge_entry(token, {"identity": json.loads(identity), "revision": revision,
                                "source_keys": [key], "source_documents": {key: deepcopy(meta)},
                                "facts": [fact for _, fact in pairs]})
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
    # 来源类型可以是ClinicalDiagnosisReview等程序名称。先还原词界，
    # 否则其Review/Note会漏过，而同文复述的final结果冒充另一份报告。
    heading = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", " ", heading)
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


def _result_signature(fact):
    """只读检测对象后的一个简单结果，不把报告日期、编号当检测值。"""
    wanted = [word for word in _tokens(fact.get("activity_name") or "") if word not in _METHOD_WORDS]
    if not wanted:
        return None
    text = str(fact.get("text") or "")
    words = [(match.group().casefold(), match.start(), match.end())
             for match in re.finditer(r"[a-z]+|\d+(?:\.\d+)?", text, re.I)
             if match.group().casefold() not in _METHOD_WORDS]
    spans = [(words[i][1], words[i + len(wanted) - 1][2]) for i in range(len(words) - len(wanted) + 1)
             if [word for word, _, _ in words[i:i + len(wanted)]] == wanted]
    # 同一检测在旧值、新值中各出现一次时不能挑选方便的一项。
    if len(spans) != 1:
        return None
    start, end = spans[0]
    clause = re.split(r";|\r?\n|(?<=[.!?])\s+", text[end:], maxsplit=1)[0].strip()
    context = text[max(0, text.rfind(";", 0, start) + 1):end] + " " + clause
    if re.search(r"\b(?:possible|possibly|suspected|uncertain|cannot|could not|may|might|no definite|not ruled out|equivocal|indeterminate|borderline|inconclusive)\b", context, re.I):
        return None
    # 只接受紧接对象的谓语；另一检测的阴性不能借给本项。
    prefix = r"(?:\s|[:=,])*(?:(?:rna|pcr|test|result|level|value|is|are|was|were|has|been|at|of)\b[\s:]*)*"
    sample = r"(?:sample|specimen|swab|blood|serum|plasma|urine|tissue|fluid)"
    method = r"(?:pcr|culture|microscopy|immunoassay|assay|testing)"
    qualifier = (r"(?:\s+(?:in|from)\s+(?:(?:the|this|your|a|an)\s+)?(?:[a-z-]+\s+){0,2}" + sample
                 + r"|\s+(?:by|using|on)\s+(?:[a-z-]+\s+){0,2}" + method + r")")
    suffix = r"(?:" + qualifier + r"){0,2}[.!]?"
    qualitative = re.fullmatch(prefix + r"(?P<value>not\s+(?:detected|found|identified|present)|detected|found|identified|present|absent|positive|negative)" + suffix, clause, re.I)
    if qualitative:
        value = qualitative.group("value").casefold()
        negative_subject = re.search(r"\b(?:no|without)\s*$", text[:start], re.I)
        polarity = "negative" if negative_subject or value.startswith("not ") or value in {"negative", "absent"} else "positive"
        if fact.get("is_negated") and polarity == "positive":
            return None
        return "qualitative", polarity
    numeric = re.fullmatch(prefix + r"(?P<operator>[<>]=?|[≤≥=])?\s*(?P<value>-?\d+(?:[.,]\d+)?)\s*(?P<unit>[a-zµμ%]+(?:\s*/\s*[a-zµμ]+)?)?" + suffix, clause, re.I)
    if numeric:
        from decimal import Decimal
        return ("quantity", numeric.group("operator") or "=",
                Decimal(numeric.group("value").replace(",", ".")),
                re.sub(r"\s+", "", numeric.group("unit") or "").casefold())
    return None


_PANEL_STOP = {"the", "your", "virus", "viruses", "rna", "dna", "antigen", "pcr", "test", "tests", "testing",
               "panel", "laboratory", "lab", "result", "results", "sample", "specimen", "both", "and", "or", "also"}


def _panel_name(text):
    from .plain_language import plain_terms
    name = plain_terms(text).casefold()
    name = re.split(r"\b(?:for|in|on|from|by|with|during|this|when|but)\b", name)[0]
    words = re.findall(r"[a-z0-9][a-z0-9-]*", name)
    while words and words[0] in {"the", "a", "an", "your"}:
        words.pop(0)  # 只去掉开头的冠词；“influenza a”里的 a 是检测项名称
    words = [word for word in words if word not in _PANEL_STOP]
    if not words or not any(re.search(r"[a-z]", word) for word in words):
        return None
    if len(" ".join(words)) < 3 or set(words) <= {"nose", "throat", "back", "of", "sample", "showed"}:
        return None
    return " ".join(words)


def _panel_results(fact):
    """一句话里的多项定性结果（“A 阳性；B 和 C 阴性”）拆成“检测项→阳/阴”的对应表。"""
    return dict(_panel_results_text(str(fact.get("text") or "")))


@lru_cache(maxsize=8192)
def _panel_results_text(text):
    return tuple(_panel_results_uncached(text).items())


def _panel_results_uncached(text):
    found = {}
    # “报告写明 A 检出，B 和 C 未检出”：去掉引子，并在两个结论之间拆开。
    text = re.sub(r"^.*?\b(?:states|stated|shows|showed|reports|reported|confirms|confirmed|says|said) that\s+", "", text, flags=re.I)
    text = re.sub(r"\b(detected|found|identified|positive|negative)\s+and\s+", r"\1; ", text, flags=re.I)
    for clause in re.split(r";|\r?\n|(?<=[.!?])\s+", text):
        clause = clause.strip().rstrip(".")
        if not clause or re.search(r"\b(?:possible|possibly|suspected|uncertain|may|might|equivocal|indeterminate|inconclusive)\b", clause, re.I):
            continue
        passive = re.search(r"(?:\b(?:was|were|is|are)\s+)?\b(not\s+)?(detected|found|identified|positive|negative)\b(?:\s+(?:in|by|on|from|using|with)\b.*)?$", clause, re.I)
        active = re.search(r"\b(detected|showed|shows|confirms|confirmed|found)\s+(.+)$", clause, re.I)
        if passive and passive.start() > 0:
            subject = clause[:passive.start()]
            polarity = "negative" if passive.group(1) or passive.group(2).casefold() == "negative" else "positive"
        elif active:
            subject = active.group(2)
            polarity = "negative" if re.search(r"\bno\s*$", clause[:active.start()], re.I) else "positive"
        else:
            continue
        # “Result: Influenza A RNA detected”取冒号后的名称；表格式“Influenza A RNA: Detected”冒号后为空，取冒号前。
        heading, _, after = subject.rpartition(":")
        subject = after if after.strip() or not heading else heading
        for part in re.split(r",|\band\b", subject):
            part_polarity = polarity
            if re.match(r"\s*(?:no|without)\b", part, re.I):
                part = re.sub(r"^\s*(?:no|without)\s+", "", part, flags=re.I)
                part_polarity = "negative" if polarity == "positive" else "positive"
            name = _panel_name(part)
            if name and len(name.split()) <= 4:
                if found.get(name, part_polarity) != part_polarity:
                    return {}
                found[name] = part_polarity
    return found


def _panel_comparison(left, right):
    lp, rp = _panel_results(left), _panel_results(right)
    shared = set(lp) & set(rp)
    if not shared:
        return "unknown"
    if any(lp[name] != rp[name] for name in shared):
        return "conflict"
    return "same" if set(lp) <= set(rp) or set(rp) <= set(lp) else "unknown"


def _result_comparison(left, right):
    """相同、确有冲突和无法比较分别处理；文字不同不等于结果矛盾。"""
    ls, rs = _subject(left), _subject(right)
    if not ls or ls != rs:
        # 检测名称写法不同（“Influenza test”与“Respiratory virus panel”）时，按逐项结果比较。
        return _panel_comparison(left, right)
    first, second = _result_signature(left), _result_signature(right)
    if first and second and first[0] == second[0]:
        if first == second:
            return "same"
        if first[0] == "qualitative" or first[0] == "quantity" and first[1] == second[1] == "=" and first[3] == second[3]:
            return "conflict"
    ln, lw, lq = _meaning(left)
    rn, rw, rq = _meaning(right)
    return "same" if ln == rn and bool(lw) and lw == rw and lq == rq else "unknown"


def _same_result(left, right):
    return _result_comparison(left, right) == "same"


def _complete_result_match(source, report):
    left, right = source["result_facts"], report["result_facts"]
    return bool(left and right) and all(any(_same_result(l, r) for r in right) for l in left) \
        and all(any(_same_result(l, r) for l in left) for r in right)


def _partial_result_match(source, report):
    return bool(source["result_facts"]) and all(any(_same_result(l, r) for r in report["result_facts"])
                                                for l in source["result_facts"])


def _matching_result_rows(source, report):
    """报告的结果摘录仅包含该报告已有且含义一致的结果事实。"""
    return [(activity, fact) for activity, fact in source["rows"]
            if fact in source["result_facts"] and any(_same_result(fact, result) for result in report["result_facts"])]


def _referenced_result_rows(source, report):
    """逐项定位复述；整份笔记的报告链接不能隐藏同页新出现的其它结果。"""
    matched = {id(fact) for _, fact in _matching_result_rows(source, report)}
    targets = set(report["source_keys"]) | set(report["identifiers"]) | {report["report_id"]}
    content = str(source["meta"].get("content") or "")
    for _, fact in source["rows"]:
        if fact not in source["result_facts"] or id(fact) in matched:
            continue
        subjects = {result["fact_id"] for result in report["result_facts"] if result.get("fact_id")
                    and _subject(fact) and _subject(fact) == _subject(result)}
        if not subjects:
            continue
        for event in fact.get("report_events", []):
            quote = str(event.get("evidence_quote") or "")
            if (event.get("report_reference") not in targets or event.get("report_revision") != report["revision"]
                    or not quote or not (quote in content or any(quote in q for q in fact.get("evidence_quotes", [])))):
                continue
            names = event.get("result_names") or [event.get("object_text") or ""]
            scopes = [scope for name in names if (scope := _named_scope(name, report))]
            if scopes and subjects.intersection(set().union(*(scope["fact_ids"] for scope in scopes))):
                matched.add(id(fact))
                break
    return [(activity, fact) for activity, fact in source["rows"] if id(fact) in matched]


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
    links = [*group["meta"].get("links", []), *(link for _, f in group["rows"] for link in f.get("source_links", []))]
    content = str(group["meta"].get("content") or "")
    for _, fact in group["rows"]:
        for event in fact.get("report_events", []):
            quote = str(event.get("evidence_quote") or "")
            if (event.get("report_reference") and quote and (quote in content
                    or any(quote in evidence for evidence in fact.get("evidence_quotes", [])))):
                links.append({"relation": "about-report", "recordKey": event["report_reference"],
                              "revisionId": event.get("report_revision")})
    return links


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
        if any(_result_comparison(fact, result) == "conflict" for result in same_subject):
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


def _legacy_associate_reports(activities: list[dict], source_documents: dict | None = None,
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
        # 修订临床笔记不等于修订它引用的检验报告。
        group["corrected"] = group["kind"] == "formal_report" and bool(operations.intersection({"correct", "amend"}))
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
            signature = json.dumps([entry.get("identity"), entry.get("revision"), sorted(entry.get("source_keys", []))], sort_keys=True)
            if not entry.get("facts") or signature in seen:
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
    linked_results = defaultdict(set)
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
            linked_results[id(source)].update(id(fact) for _, fact in _referenced_result_rows(source, report))

    output = []
    for report in reports:
        suppressed = linked_results[id(report)]
        if suppressed:
            remaining = [fact for fact in report["result_facts"] if id(fact) not in suppressed]
            if not remaining:
                continue
            report = {**report, "result_facts": remaining}
        result_rows = [(a, f) for a, f in report["rows"] if f in report["result_facts"]]
        review = {"state": "not_recorded"}
        discussion = {"state": "not_recorded"}
        result_contact = {"state": "not_recorded"}
        partial_discussions = []
        partial_reviews = []
        related = []
        for source, basis, matched_report in sorted(associations[(report["report_id"], report["revision"])], key=lambda pair: (_stamp(pair[0]["time"]), pair[0]["source_keys"])):
            earlier_revision = bool(matched_report.get("earlier_revision"))
            excerpt_rows = _matching_result_rows(source, matched_report)
            excerpt_facts = [fact for _, fact in excerpt_rows]
            if earlier_revision:
                if not excerpt_rows:
                    continue
                ids = sorted({a["id"] for a, _ in excerpt_rows})
                related.append({"message_id": "record-" + sha256(json.dumps(source["identity"], sort_keys=True).encode()).hexdigest()[:20],
                                "source_kind": source["kind"], "source_keys": source["source_keys"],
                                "fact_ids": sorted({f["fact_id"] for f in excerpt_facts if f.get("fact_id")}),
                                "subject_fact_ids": sorted({r["fact_id"] for r in matched_report["result_facts"] if r.get("fact_id")
                                                            and any(_same_result(f, r) for f in excerpt_facts)}),
                                "activity_id": ids[0] if len(ids) == 1 else None,
                                "activity_ids": ids, "sent_at": source["time"],
                                "patient_title": "Message about an earlier report" if source["kind"] == "patient_message" else "Care record about an earlier report",
                                "text": " ".join(f.get("text", "") for f in excerpt_facts),
                                "patient_text": " ".join(dict.fromkeys(f.get("patient_text") or f.get("text", "") for f in excerpt_facts if f.get("text"))),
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
            if source["kind"] in {"patient_message", "clinical_recap"} and excerpt_rows:
                ids = sorted({a["id"] for a, _ in excerpt_rows})
                related.append({"message_id": "record-" + sha256(json.dumps(source["identity"], sort_keys=True).encode()).hexdigest()[:20],
                                "source_kind": source["kind"], "source_keys": source["source_keys"],
                                "fact_ids": sorted({f["fact_id"] for f in excerpt_facts if f.get("fact_id")}),
                                "subject_fact_ids": sorted({r["fact_id"] for r in report["result_facts"] if r.get("fact_id")
                                                            and any(_same_result(f, r) for f in excerpt_facts)}),
                                "activity_id": ids[0] if len(ids) == 1 else None,
                                "activity_ids": ids, "sent_at": source["time"],
                                "patient_title": "Message about your test result" if source["kind"] == "patient_message" else "Result review in your care record",
                                "text": " ".join(f.get("text", "") for f in excerpt_facts),
                                "patient_text": " ".join(dict.fromkeys(f.get("patient_text") or f.get("text", "") for f in excerpt_facts if f.get("text"))),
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
            summary = "Your records do not show that this result was discussed with you. If you have questions, ask your care team."
        output.append({**report, "rows": result_rows, "clinical_review": review,
                       "patient_discussion": discussion, "result_contact": result_contact,
                       "partial_discussions": partial_discussions, "partial_reviews": partial_reviews,
                       "related_messages": related, "review_summary_text": summary,
                       "review_status": "discussed" if discussion["state"] == "recorded" else
                           "reviewed" if review["state"] == "recorded" else
                           "awaiting_discussion" if discussion["state"] == "scheduled" else "not_recorded"})
    return output


_NAME_FILLER = {"the", "this", "these", "those", "your", "its", "of", "for", "from", "and",
                "report", "reports", "result", "results", "finding", "findings", "test", "tests", "testing",
                "final", "current", "corrected", "original", "laboratory", "lab", "review", "reviewed",
                "was", "were", "is", "are", "has", "been", "showed", "shows", "recorded", "available",
                "detected", "not", "determine", "assessment", "patient", "with", "to", "rna", "pcr",
                "call", "calls", "telephone", "phone", "booked", "arranged", "planned", "scheduled", "expected",
                "window", "about", "reviewing", "explained", "discussed", "mentioned", "separate"}
_MONTH_NUMBERS = {name: number for number, name in enumerate((
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december"), 1)}
_MONTH_NUMBERS.update({"jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7,
                       "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12})
_MONTH_NAME_TOKENS = set(_MONTH_NUMBERS)


def _name_tokens(value):
    text = str(value).casefold()
    text = re.sub(r"^\s*(?:a|an)\s+", "", text)
    for pattern, replacement in ((r"\bx[ -]?ray\b|\bradiograph(?:y|s|ic)?\b", " xray "),
                                 (r"\bultrasonograph(?:y|ic)?\b|\bsonograph(?:y|ic)?\b", " ultrasound "),
                                 (r"\bmagnetic resonance(?: imaging)?\b", " mri "),
                                 (r"\bcomputed tomography\b", " ct ")):
        text = re.sub(pattern, replacement, text)
    return set(_tokens(text)) - _NAME_FILLER


def _report_names(report):
    """报告整体名称来自标题或原文明确的主检查，不把某项结果当整份报告。"""
    names = [str(report["meta"].get(k) or "") for k in ("documentType", "recordType", "title")]
    content = str(report["meta"].get("content") or "")
    # 此类栏目写的是检查名称，而不是结果条目；例如 Analysis: ... PCR panel。
    names.extend(match.group(1) for match in re.finditer(
        r"^\s*(?:analysis|examination|exam|study|test|investigation)\s*:\s*([^\r\n]+)", content, re.I | re.M))
    # 部分报告标题只写专业部门，正文 Result 明确点名主检查。
    # 只取动作前的明确主语；不能把整段匹配词或药敏栏目扩大为整份报告。
    primary = [match.group(1).strip() for match in re.finditer(
        r"^\s*Result\s*:\s*(?:The\s+)?(.+?)\s+(?:was|were|is|are|has|have|showed|shows|grew|detected|identified|revealed)\b",
        content, re.I | re.M)]
    subjects = {frozenset(_name_tokens(value)) for value in primary if _name_tokens(value)}
    heading_tokens = set().union(*(_name_tokens(name) for name in names))
    if len(subjects) == 1 and "panel" not in heading_tokens:
        subject = set(next(iter(subjects)))
        if subject.intersection(heading_tokens) and any(subject == _name_tokens(f.get("activity_name", "")) for f in report["result_facts"]):
            names.extend(primary)
    return names


def _named_scope(name, report):
    """返回明确点名的条目；点名报告种类不等于点名每个检测结果。"""
    wanted = _name_tokens(name)
    if not wanted:
        return None
    findings = {f["fact_id"] for f in report["result_facts"] if f.get("fact_id")
                and wanted <= _name_tokens(f.get("activity_name", ""))}
    report_named = any(wanted <= _name_tokens(title) for title in _report_names(report))
    all_ids = {f["fact_id"] for f in report["result_facts"] if f.get("fact_id")}
    if not findings and not report_named:
        # 面板报告的名称是“呼吸道病毒面板”，点名的是其中的检测项（“influenza B RNA”）。
        key = _panel_name(name)
        panels = {f["fact_id"]: _panel_results(f) for f in report["result_facts"] if f.get("fact_id")}
        hits = {fact_id for fact_id, panel in panels.items() if key and key in panel}
        if not hits:
            return None
        return {"fact_ids": hits, "whole": False, "panel_keys": {fact_id: {key} for fact_id in hits},
                "panel_all": {fact_id: set(panels[fact_id]) for fact_id in hits}}
    # 如“甲流”，只覆盖该条；如“MRI 报告”，是报告层级的记录。
    return {"fact_ids": all_ids if report_named else findings, "whole": report_named or findings == all_ids}


def _dated_report_title(name, report):
    """Match an explicitly referenced report title with its recorded date."""
    wanted = _name_tokens(name)
    if not wanted:
        return False
    text = str(name)
    month_pattern = "|".join(sorted(_MONTH_NAME_TOKENS, key=len, reverse=True))
    date_patterns = (
        rf"\b(?P<day>\d{{1,2}})\s+(?P<month>{month_pattern})\s+(?P<year>\d{{4}})\b",
        r"\b(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})\b",
        rf"\b(?P<month>{month_pattern})\s+(?P<day>\d{{1,2}}),?\s+(?P<year>\d{{4}})\b",
    )
    parsed_dates = []
    for pattern in date_patterns:
        for match in re.finditer(pattern, text, re.I):
            month = match.group("month").casefold()
            if not month.isdigit():
                month = str(_MONTH_NUMBERS[month])
            try:
                parsed_dates.append(date(int(match.group("year")), int(month), int(match.group("day"))).isoformat())
            except ValueError:
                return False
    if len(set(parsed_dates)) != 1:
        return False
    report_dates = {day for value in [report.get("time"), *(f.get("occurred_at") or f.get("clinical_time")
                                                                  for f in report.get("result_facts", []))]
                    if (day := local_day(value))}
    if parsed_dates[0] not in report_dates:
        return False
    for title in _report_names(report):
        title_tokens = _name_tokens(title)
        qualifiers = wanted - title_tokens
        if (title_tokens and title_tokens <= wanted and qualifiers
                and all(token in _MONTH_NAME_TOKENS or token.isdigit() for token in qualifiers)):
            return True
    return False


def _event_time(event):
    if event.get("event_time_qualified"):
        return event.get("occurred_at")
    if event.get("occurred_at"):
        return event["occurred_at"]
    values = [f.get("occurred_at") or f.get("performed_start") or f.get("clinical_time")
              for _, f in event["rows"]]
    return next((value for value in values if value), None) or event["source"]["meta"].get("clinical_time") or event["source"]["time"]


def _event_after_report(event, report, when=None):
    """核对先后与展示发生时间分开；未知动作时间不借检测日期。"""
    when = when or _event_time(event)
    boundary = _review_boundary(report)
    if boundary == float("-inf"):
        return True
    if when:
        if re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", str(when)):
            # 只有日期或月份时，不能补午夜来判为同日报告之前。
            day = datetime.fromtimestamp(boundary, ZoneInfo("Europe/Helsinki")).date().isoformat()
            return str(when) >= day[:len(str(when))]
        return _stamp(when) >= boundary
    # 只能证明这条动作已在此时被记录，返回值不会写进 occurred_at。
    documented = event["source"]["meta"].get("authored_at") or event["source"]["time"]
    return _stamp(documented) >= boundary


def _event_links(event):
    # 来源级链接可限定候选；明确到事件的引用优先，不能被另一句覆盖。
    reference = event.get("report_reference")
    if reference:
        return [{"relation": "about-report", "recordKey": reference, "revisionId": event.get("report_revision")}]
    return _links({**event["source"], "rows": event["rows"]})


def _event_compatible(event, report):
    episodes = {f.get("episode_id") for _, f in event["rows"] if f.get("episode_id")}
    if not episodes:
        episodes = {v for v in [event["source"]["meta"].get("conditionEpisodeId"), event["source"]["meta"].get("episodeId")] if v}
    return not (episodes and _episodes(report) and not episodes.intersection(_episodes(report)))


def _planned_report_action(event):
    if event.get("status") != "planned" or event.get("action") not in {"review", "contact"}:
        return False
    quote = " ".join((event.get("object_text", ""), event.get("evidence_quote", "")))
    if not re.search(r"\b(?:report|results?|test result)\b", quote, re.I):
        return False
    if event["action"] == "review":
        return bool(re.search(
            r"\b(?:will|would|plans? to|is going to|shall)\b.{0,70}\b(?:review|recheck|check|read|interpret)\b",
            quote, re.I))
    return bool(re.search(r"\bsecure\s+(?:patient\s+)?message\b", quote, re.I)
                and re.search(r"\b(?:will|would|plans? to|is going to|shall)\b.{0,90}\b(?:send|share|message)\b",
                              quote, re.I))


def _planned_report_scope(event, report):
    """Bind an explicitly future report action only to its episode's sole report."""
    if not _planned_report_action(event) or event.get("result_names"):
        return None
    object_tokens = _name_tokens(event.get("object_text", "")) - {
        "secure", "message", "contact", "care", "plan"}
    if object_tokens:
        return None
    event_episodes = {fact.get("episode_id") for _, fact in event["rows"] if fact.get("episode_id")}
    event_episodes.update(value for value in (event["source"]["meta"].get("conditionEpisodeId"),
                                               event["source"]["meta"].get("episodeId")) if value)
    report_episodes = _episodes(report)
    if len(event_episodes) != 1 or event_episodes != report_episodes or len(report_episodes) != 1:
        return None
    fact_ids = {fact["fact_id"] for fact in report["result_facts"] if fact.get("fact_id")}
    if not fact_ids:
        return None
    return {"fact_ids": fact_ids, "whole": True, "basis": "unique_report_in_same_episode"}


def _reference_scope(event, report):
    wanted = set(report["source_keys"]) | set(report.get("identifiers", [])) | {report["report_id"], str(report["identity"][-1])}
    links = [link for link in _event_links(event) if link.get("relation") in _REPORT_RELATIONS]
    matching = [link for link in links if (link.get("recordKey") or link.get("sourceKey") or link.get("targetKey") or link.get("reportId")) in wanted
                and (not (link.get("revisionId") or link.get("reportRevision") or link.get("sourceRevision"))
                     or (link.get("revisionId") or link.get("reportRevision") or link.get("sourceRevision")) == report["revision"])]
    if not matching:
        return None
    # 对更正内容不能凭只有报告编号、没有版本的旧讨论自动继承。
    if report["corrected"] and not any(link.get("revisionId") or link.get("reportRevision") or link.get("sourceRevision") for link in matching):
        if not _complete_result_match(event["source"], report):
            return None
    return {"fact_ids": {f["fact_id"] for f in report["result_facts"] if f.get("fact_id")}, "whole": True}


def _local_result_rows(event):
    """只在同段清楚前文中解析“这份结果”，不向其它文档借对象。"""
    quote = event["evidence_quote"]
    content = str(event["source"]["meta"].get("content") or "")
    local = quote
    for line in content.splitlines():
        if quote in line:
            before = line.split(quote, 1)[0]
            # 同一行中最近一句可作明确前文，不把整份混合记录作为上下文。
            sentences = re.split(r"(?<=[.!?])\s+", before.strip())
            local = (sentences[-1] + " " if sentences else "") + quote
            break
    return [f for f in event["source"]["result_facts"]
            if any(q and q in local for q in f.get("evidence_quotes", []))]


def _result_evidence_fragments(fact, event, report):
    """按原句明确的并列结果核对对象，不要求模型恰好把每项拆成独立事实。"""
    fragments = []
    # 只读事件同段已有的原文证据；不能从记录的其它结果段借对象。
    quotes = [quote for quote in fact.get("evidence_quotes", [])
              if quote and quote in event["evidence_quote"]]
    predicate = re.compile(r"\b(?:(?:is|are|was|were|has been|have been)\s+)?(?:not\s+)?(?:detected|found|present|identified|positive|negative|absent)\b", re.I)
    for quote in quotes:
        for clause in re.split(r";|(?<=[.!?])\s+|\r?\n", quote):
            clause = re.sub(r"^\s*(?:Result review|Result|Findings|Impression|Analysis)\s*:\s*", "", clause, flags=re.I)
            parts = re.split(r"\s+and\s+", clause, flags=re.I)
            predicates = [match.group(0) for part in parts for match in predicate.finditer(part)]
            for part in parts:
                # “A and B were not detected”中，共用的谓语对两项均适用；
                # 两项各有谓语或语义不清时不共享。
                if len(parts) > 1 and len(predicates) == 1 and not predicate.search(part):
                    part = part.strip() + " " + predicates[0]
                tokens = _name_tokens(part)
                matches = [result for result in report["result_facts"]
                           if _name_tokens(result.get("activity_name", ""))
                           and _name_tokens(result.get("activity_name", "")) <= tokens]
                if len({_subject(result) for result in matches}) != 1:
                    continue
                for result in matches:
                    fragments.append({**fact, "activity_name": result.get("activity_name"),
                                      "text": part.strip(), "is_negated": False})
    return fragments


def _local_fact_matches(fact, event, report):
    return [fact, *_result_evidence_fragments(fact, event, report)]


def _content_scope(event, report, *, local=False):
    facts = _local_result_rows(event) if local else event["source"]["result_facts"]
    expanded = [variant for fact in facts for variant in _local_fact_matches(fact, event, report)]
    matched = {r["fact_id"] for r in report["result_facts"] if r.get("fact_id")
               and any(_same_result(f, r) for f in expanded)}
    if not matched:
        return None
    # 同一对象的矛盾值不能用引用或名字抵消。
    for fact in facts:
        own = [r for r in report["result_facts"] if _subject(fact) and _subject(fact) == _subject(r)]
        if any(_result_comparison(variant, result) == "conflict"
               for variant in _local_fact_matches(fact, event, report) for result in own):
            return None
    return {"fact_ids": matched, "whole": matched == {f["fact_id"] for f in report["result_facts"] if f.get("fact_id")}}


def _source_result_scope(event, report):
    """Use complete, matching findings in the same note to identify a generic report review."""
    source_facts = event["source"]["result_facts"]
    quotes = list(dict.fromkeys(quote for fact in source_facts for quote in fact.get("evidence_quotes", [])
                                if quote))
    if not quotes:
        return None
    evidence_event = {**event, "evidence_quote": "\n".join(quotes)}
    source_rows = _local_result_rows(evidence_event)
    report_ids = {fact["fact_id"] for fact in report["result_facts"] if fact.get("fact_id")}
    matched = set()
    for fact in source_rows:
        variants = _local_fact_matches(fact, evidence_event, report)
        own = [result for result in report["result_facts"]
               if _subject(fact) and _subject(fact) == _subject(result)]
        if any(_result_comparison(variant, result) == "conflict" for variant in variants for result in own):
            return None
        matched_for_fact = {result["fact_id"] for result in report["result_facts"] if result.get("fact_id")
                            and any(_same_result(variant, result) for variant in variants)}
        if not matched_for_fact:
            return None
        matched.update(matched_for_fact)
    if matched != report_ids:
        return None
    return {"fact_ids": matched, "whole": True}


def _event_scope(event, report):
    if not _event_compatible(event, report):
        return None
    planned_scope = _planned_report_scope(event, report)
    when = _event_time(event)
    if event["status"] == "planned":
        scheduled = next((f.get("scheduled_start") for _, f in event["rows"] if f.get("scheduled_start")), None)
        when = scheduled or when
        if planned_scope and scheduled and not _event_after_report(event, report, scheduled):
            return None
    if not planned_scope and not _event_after_report(event, report, when):
        return None
    test_date = event.get("test_date")
    if test_date:
        report_dates = {str(report["time"])[:10], *(str(f.get("occurred_at") or f.get("clinical_time") or "")[:10] for f in report["result_facts"])}
        if not any(date and date.startswith(test_date) for date in report_dates):
            return None
    explicit = _reference_scope(event, report)
    links = [link for link in _event_links(event) if link.get("relation") in _REPORT_RELATIONS]
    if links and explicit is None:
        return None
    if event.get("report_revision") and event["report_revision"] != report["revision"]:
        return None
    for stated in _local_result_rows(event):
        same_subject = [f for f in report["result_facts"] if _subject(stated) and _subject(stated) == _subject(f)]
        if any(_result_comparison(variant, result) == "conflict"
               for variant in _local_fact_matches(stated, event, report) for result in same_subject):
            return None
    names = [n for n in event.get("result_names", []) if _name_tokens(n)]
    if not names and _name_tokens(event.get("object_text", "")):
        names = [event["object_text"]]
    scopes = [scope for name in names if (scope := _named_scope(name, report))]
    if names and not scopes:
        # 明确点名的另一检查不能向同段借结果或来源级引用。
        # 只有旧缓存把整句当对象且未点名别的报告时，才解析该句本身的结果。
        if explicit and not event.get("result_names") and _dated_report_title(event.get("object_text"), report):
            scope = explicit
        elif planned_scope:
            scope = planned_scope
        else:
            if event.get("result_names") or not event.get("legacy") or not _statement_subject_matches(event["evidence_quote"], report):
                return None
            content_scope = _content_scope(event, report, local=True)
            if content_scope is None:
                return None
            scope = content_scope
    elif scopes:
        ids = set().union(*(scope["fact_ids"] for scope in scopes))
        named, every = {}, {}
        for item in scopes:
            for fact_id, keys in item.get("panel_keys", {}).items():
                named.setdefault(fact_id, set()).update(keys)
                every[fact_id] = item["panel_all"][fact_id]
        # 面板里只点名了一部分检测项时，不算讨论了整份报告。
        covered = all(named[fact_id] >= every[fact_id] for fact_id in named)
        scope = {"fact_ids": ids, "whole": any(scope["whole"] for scope in scopes)
                 or (covered and ids == {f["fact_id"] for f in report["result_facts"] if f.get("fact_id")})}
    elif explicit:
        scope = explicit
    elif planned_scope:
        scope = planned_scope
    elif event["action"] == "review":
        scope = _source_result_scope(event, report)
        if scope is None:
            scope = _content_scope(event, report, local=True)
            if scope is None:
                return None
        else:
            scope = {**scope, "basis": "same_source_report_results"}
    else:
        scope = _content_scope(event, report, local=True)
        if scope is None:
            return None
    if report["corrected"] and not (explicit or event.get("report_revision")):
        # 名字相同不证明讨论了更正后的版本；完整当前结果才可消歧。
        current_content = _content_scope(event, report, local=True)
        if current_content is None or not current_content["whole"]:
            return None
    basis = scope.get("basis") or ("explicit_report_reference" if explicit else
                                    "named_report_subject" if scopes else "same_paragraph_result_content")
    return {**scope, "basis": basis}


def _patient_event_object(event, report=None, scope=None):
    if report and scope and scope.get("whole"):
        return "this test result", False
    objects = [value.strip() for value in str(event.get("object_text") or "").split(";") if value.strip()]
    quote = event["evidence_quote"]
    generic = {"some", "any", "all", "several", "following", "above", "below", "previous", "earlier", "recent", "various",
               "it", "them", "that", "her", "his", "their", "my", "our", "a", "an", "one", "ones", "two", "other"}
    if not objects or not all(value.casefold() in quote.casefold() and _name_tokens(value) - generic for value in objects):
        return "test results", False
    # 只转述已命名且能逐项核对的对象；不向别的来源借检查名。
    label = patient_wording(" and ".join(objects))
    label = re.sub(r"\bglucose[- ]monitor\b", "blood sugar monitor", label, flags=re.I)
    label = re.sub(r"^(The|This|These|Those)\b", lambda match: match.group(0).lower(), label)
    return label, True


def _event_evidence(event, report=None, scope=None):
    rows = event["rows"]
    evidence_rows = [*rows, *event.get("supporting_rows", [])]
    source = event["source"]
    episodes = {f.get("episode_id") for _, f in rows if f.get("episode_id")}
    episodes.update(v for v in [source["meta"].get("conditionEpisodeId"), source["meta"].get("episodeId")] if v)
    evidence = {"event_id": event["event_id"], "action": event["action"], "status": event["status"],
                "performer_role": event.get("performer_role"), "responsible_role": event.get("performer_role"),
                "recipient": event.get("recipient", "unspecified"), "object_text": event.get("object_text"),
                "activity_id": rows[0][0].get("id"), "fact_ids": sorted({f["fact_id"] for _, f in evidence_rows if f.get("fact_id")}),
                "source_keys": event.get("source_keys", source["source_keys"]), "evidence_fact_ids": sorted({f["fact_id"] for _, f in evidence_rows if f.get("fact_id")}),
                "evidence_quotes": list(dict.fromkeys([event["evidence_quote"], *event.get("supporting_quotes", [])])), "occurred_at": _event_time(event),
                "recorded_at": source["meta"].get("authored_at") or source["time"],
                "recorded_by_role": source["meta"].get("author_role"), "episode_ids": sorted(episodes)}
    if event.get("event_ids"):
        evidence["event_ids"] = event["event_ids"]
    if event["action"] == "contact":
        quote = event["evidence_quote"]
        evidence["contact_mode"] = "phone" if re.search(r"\b(?:telephone|phone|call)\b", quote, re.I) else "message" if re.search(r"\b(?:message|portal|letter|email)\b", quote, re.I) else "unspecified"
    if report:
        evidence.update(report_id=report["report_id"], report_revision=report["revision"],
                        subject_fact_ids=sorted(scope["fact_ids"]), matched_subject_fact_ids=sorted(scope["fact_ids"]),
                        scope="report" if scope["whole"] else "findings", association_basis=scope["basis"])
        if scope.get("object_event_ids"):
            evidence["object_event_ids"] = scope["object_event_ids"]
            evidence["object_evidence_fact_ids"] = scope["object_evidence_fact_ids"]
    role = _role_label(event.get("performer_role"))
    object_label, object_identified = _patient_event_object(event, report, scope)
    evidence["object_identified"] = object_identified
    if event["action"] == "reference":
        evidence["patient_text"] = "This report is mentioned in your care record."
    elif event["action"] == "review":
        evidence["patient_text"] = (role + " plans to review " + object_label + "."
                                     if event["status"] == "planned"
                                     else role + " reviewed " + object_label + ".")
    elif event["action"] == "discussion":
        target = "your caregiver" if event.get("recipient") == "caregiver" else "you" if event.get("recipient") == "patient" else "a clinician"
        evidence["patient_text"] = role + " discussed " + object_label + (" and your care plan" if re.search(r"\b(?:prior|care) plan\b", event["evidence_quote"], re.I) else "") + " with " + target + "."
    else:
        target = "your caregiver" if event.get("recipient") == "caregiver" else "you"
        if event["status"] == "planned" and evidence["contact_mode"] == "message" \
                and _planned_report_action(event):
            evidence["patient_text"] = role + " plans to send a secure message about this result."
        elif event["status"] == "completed" and evidence["contact_mode"] == "message":
            evidence["patient_text"] = "A message about these results was sent to " + target + "."
        elif event["status"] == "completed" and evidence["contact_mode"] == "phone":
            evidence["patient_text"] = ("Your caregiver was contacted by phone about these results." if target == "your caregiver"
                                         else "The results call took place.")
        else:
            label = "results call" if evidence["contact_mode"] == "phone" else "contact about your results"
            evidence["patient_text"] = "The " + label + " took place." if event["status"] == "completed" else "A " + label + " is arranged."
    return evidence


def _contact_summary(contacts):
    """短摘要保留已发生的不同联系方式和对象，晚到消息不能抹去已完成电话。"""
    known = {(entry.get("contact_mode"), entry.get("recipient")): entry for entry in contacts
             if entry.get("contact_mode") in {"phone", "message"}}
    lines = []
    for mode in ("phone", "message"):
        for recipient in ("patient", "caregiver"):
            entry = known.get((mode, recipient))
            if entry:
                lines.append(entry["patient_text"])
    if not lines and contacts:
        return "Contact about your results is recorded."
    return " ".join(dict.fromkeys(lines))


def _review_summary(report):
    """分别说明查看、联系和解释，缺少解释证据不等于确定没有发生。"""
    review, discussion = report["clinical_review"], report["patient_discussion"]
    planned_contact = report["result_contact"].get("state") == "scheduled"
    lines = []
    if review["state"] == "recorded":
        lines.append(f"{_role_label(review.get('responsible_role'))} reviewed this test result.")
    elif report["partial_reviews"]:
        lines.extend(f"{_role_label(event.get('responsible_role'))} reviewed part of this report."
                     for event in report["partial_reviews"])
        lines.append("Review of the full report is not recorded here.")
    contacts = _contact_summary(report["result_contacts"])
    if contacts:
        lines.append(contacts)
    # 计划联系由当前安排适用性处理；历史计划不能在摘要中再次成为承诺。
    if discussion["state"] == "recorded":
        target = "your caregiver" if discussion.get("recipient") == "caregiver" else "you"
        lines.append(f"{_role_label(discussion.get('responsible_role'))} discussed this result with {target}.")
    partial = [event for event in report["partial_discussions"]
               if discussion["state"] != "recorded" or event.get("recipient") != discussion.get("recipient")]
    for event in partial:
        target = "your caregiver" if event.get("recipient") == "caregiver" else "you"
        lines.append(f"{_role_label(event.get('responsible_role'))} discussed part of this report with {target}.")
    # 已经有电话或消息把结果告诉了患者：再说“看不出和您讨论过”只会让人以为还欠一次解释。
    if discussion["state"] != "recorded" and not planned_contact:
        if partial:
            lines.append("Discussion of the full report is not recorded here.")
        elif not contacts:
            lines.append("Your records do not show that this result was discussed with you. If you have questions, ask your care team.")
    return " ".join(dict.fromkeys(lines))


def _report_candidates(reports, retained_versions):
    formal = [r for r in reports if r["kind"] == "formal_report"]
    candidates = list(formal)
    for current in formal:
        for entry in retained_versions or []:
            if list(entry.get("identity") or []) != list(current["identity"]) or set(entry.get("source_keys", [])) & set(current["source_keys"]):
                continue
            key = entry["source_keys"][0]
            meta = deepcopy(entry.get("source_documents", {}).get(key, {}))
            if not (meta.get("conditionEpisodeId") or meta.get("episodeId")) and len(_episodes(current)) == 1:
                meta["conditionEpisodeId"] = next(iter(_episodes(current)))
            candidates.append({**current, "revision": entry.get("revision"), "source_keys": entry["source_keys"],
                               "result_facts": deepcopy(entry["facts"]), "meta": meta,
                               "time": meta.get("clinical_time") or current["time"], "corrected": False,
                               "earlier_revision": True, "current_revision": current["revision"]})
    return candidates


def _source_results_contact(event):
    """独立电话事实只在明确的同次结果电话上下文中借已定位的查看对象。"""
    if _name_tokens(event.get("object_text", "")):
        return False
    quote = event["evidence_quote"]
    if re.search(r"\bresults? call\b", quote, re.I):
        return True
    source = event["source"]["meta"]
    heading = str(source.get("documentType") or "")
    return bool(re.search(r"\bresults?\b", heading, re.I)
                and re.search(r"\b(?:telephone|phone|call)\b", heading, re.I)
                and re.search(r"^\s*Results? review\s*:", str(source.get("content") or ""), re.I | re.M)
                and re.match(r"\s*(?:Telephone|Phone)(?: review| contact)?\s*:", quote, re.I))


def _same_statement_scopes(rows):
    """同一证据段中分别提取的结果对象可以合并，跨句或跨次查看不能冒充整份。"""
    grouped = defaultdict(list)
    for event, scope, report in rows:
        token = (event["action"], event["status"], tuple(event["source"]["identity"]),
                 event["source"]["revision"], event["evidence_quote"],
                 event.get("performer_role"), event.get("recipient"))
        grouped[token].append((event, scope, report))
    result = []
    for group in grouped.values():
        for event in _same_statement_events([event for event, _, _ in group]):
            event_ids = set(event.get("event_ids", [event["event_id"]]))
            included = [(item, scope, report) for item, scope, report in group
                        if set(item.get("event_ids", [item["event_id"]])).intersection(event_ids)]
            report = included[0][2]
            ids = set().union(*(scope["fact_ids"] for _, scope, _ in included))
            all_ids = {f["fact_id"] for f in report["result_facts"] if f.get("fact_id")}
            scope = {"fact_ids": ids, "whole": any(s["whole"] for _, s, _ in included) or ids == all_ids,
                     "basis": included[0][1]["basis"]}
            result.append((event, scope, report))
    return result


def _resolve_report_events(activities, source_documents, retained_versions):
    reports = _legacy_associate_reports(activities, source_documents, retained_versions)
    candidates = _report_candidates(reports, retained_versions)
    groups = _source_groups(activities, source_documents or {})
    events = canonical_report_events([event for group in groups if group["kind"] != "formal_report" for event in source_events(group)])
    resolved, unresolved = defaultdict(list), []
    unresolved_inputs = {}
    pending_contacts = []
    for event in events:
        if event["status"] not in {"completed", "planned"}:
            continue
        targets = [(report, scope) for report in candidates if (scope := _event_scope(event, report))]
        # 同一事件可以明确提多份报告；同名重复检查或旧新版竞争则不能猜。
        named = event.get("result_names") or ([event["object_text"]] if _name_tokens(event.get("object_text")) else [])
        if (_planned_report_action(event) and not event.get("result_names")
                and _name_tokens(event.get("object_text", "")) <= {
                    "secure", "message", "contact", "result", "results", "report", "test", "care", "plan"}):
            named = []
        if len(targets) > 1:
            signatures = []
            for report, scope in targets:
                signatures.append({i for i, name in enumerate(named) if _named_scope(name, report)})
            overlaps = any(left & right for i, left in enumerate(signatures) for right in signatures[i + 1:])
            if not named or overlaps or len({(tuple(r["identity"]), r["revision"]) for r, _ in targets}) != len(targets):
                targets = []
        if not targets and event["action"] == "contact" and _source_results_contact(event):
            pending_contacts.append(event)
            continue
        if not targets:
            possible = [{"report_id": r["report_id"], "report_revision": r["revision"], "source_keys": r["source_keys"]}
                        for r in candidates if _event_compatible(event, r) and _event_after_report(event, r)]
            unresolved_inputs[event["event_id"]] = (event, possible)
        for report, scope in targets:
            resolved[(report["report_id"], report["revision"])].append((event, scope, report))
    for key, rows in list(resolved.items()):
        resolved[key] = _same_statement_scopes(rows)
    for event in pending_contacts:
        matches = [(key, row) for key, rows in resolved.items() for row in rows
                   if row[0]["source"] is event["source"] and row[0]["action"] == "review" and row[0]["status"] == "completed"
                   and _event_compatible(event, row[2]) and (
                       not _event_time(row[0]) or not _event_time(event)
                       or _stamp(_event_time(row[0])) == _stamp(_event_time(event)))]
        keys = {key for key, row in matches}
        if len(keys) == 1:
            key, (_, scope, report) = matches[0]
            scope = {**scope, "basis": "same_source_result_review",
                     "object_event_ids": sorted({event_id for _, (review, _, _) in matches
                                                 for event_id in review.get("event_ids", [review["event_id"]])}),
                     "object_evidence_fact_ids": sorted({fact["fact_id"] for _, (review, _, _) in matches
                                                        for _, fact in review["rows"] if fact.get("fact_id")})}
            resolved[key].append((event, scope, report))
        else:
            unresolved_inputs[event["event_id"]] = (event, [])
    # 已关联与未关联部分分别合并；同句另一份报告未知时不能被已知部分吞掉。
    for event in _same_statement_events([item[0] for item in unresolved_inputs.values()]):
        identifiers = event.get("event_ids", [event["event_id"]])
        candidates = {json.dumps(candidate, sort_keys=True): candidate
                      for identifier in identifiers if identifier in unresolved_inputs
                      for candidate in unresolved_inputs[identifier][1]}
        named = event.get("result_names") or _name_tokens(event.get("object_text", ""))
        evidence = _event_evidence(event)
        evidence.update(reason="report_object_ambiguous_or_unmatched" if named else "report_object_not_identified",
                        candidate_reports=[candidates[key] for key in sorted(candidates)], resolution="unresolved")
        unresolved.append(evidence)
    for report in reports:
        report.update(clinical_review={"state": "not_recorded"}, patient_discussion={"state": "not_recorded"},
                      result_contact={"state": "not_recorded"}, result_contacts=[], partial_reviews=[], partial_discussions=[], references=[], report_events=[], earlier_report_events=[])
        # 明确针对旧版本的动作仍是历史事实；不要求为了保留讨论重复结果值，
        # 也不允许它们搬到当前报告的查看、解释或等待状态中。
        related_records = {(tuple(item.get("source_keys", [])), item.get("related_report_revision")): item
                           for item in report["related_messages"] if item.get("related_to_earlier_revision")}
        for (report_id, revision), historical_rows in resolved.items():
            if report_id != report["report_id"] or revision == report["revision"]:
                continue
            for event, scope, earlier in historical_rows:
                evidence = _event_evidence(event, earlier, scope)
                report["earlier_report_events"].append(evidence)
                key = (tuple(event["source"]["source_keys"]), revision)
                if key in related_records:
                    record = related_records[key]
                    record.setdefault("report_events", []).append(evidence)
                    for field, addition in (("text", event["evidence_quote"]), ("patient_text", evidence["patient_text"])):
                        if addition not in record.get(field, ""):
                            record[field] = (record.get(field, "") + " " + addition).strip()
                    for field in ("fact_ids", "subject_fact_ids"):
                        record[field] = sorted(set(record.get(field, [])) | set(evidence[field]))
                    record["text_kind"] = "report_record"
                    continue
                token = json.dumps([report_id, revision, event["event_id"]], sort_keys=True)
                record = {"message_id": "record-event-" + sha256(token.encode()).hexdigest()[:20],
                    "source_kind": event["source"]["kind"], "source_keys": evidence["source_keys"],
                    "fact_ids": evidence["fact_ids"], "subject_fact_ids": evidence["subject_fact_ids"],
                    "activity_id": evidence["activity_id"], "activity_ids": sorted({a["id"] for a, _ in event["rows"]}),
                    "sent_at": event["source"]["time"],
                    "patient_title": "Message about an earlier report" if event["source"]["kind"] == "patient_message" else "Care record about an earlier report",
                    "text": event["evidence_quote"], "patient_text": evidence["patient_text"],
                    "related_to_earlier_revision": True, "related_report_revision": revision,
                    "related_report_source_keys": earlier["source_keys"], "current_report_id": report["report_id"],
                    "text_kind": "report_event", "report_events": [evidence], "association_basis": scope["basis"]}
                report["related_messages"].append(record)
                related_records[key] = record
        current = resolved[(report["report_id"], report["revision"])]
        for event, scope, _ in sorted(current, key=lambda row: (_stamp(_event_time(row[0])), row[0]["event_id"])):
            evidence = _event_evidence(event, report, scope)
            report["report_events"].append(evidence)
            if event["action"] == "reference":
                report["references"].append(evidence)
            elif event["action"] == "review" and event["status"] == "completed":
                if scope["whole"]:
                    report["clinical_review"] = {"state": "recorded", **evidence}
                else:
                    report["partial_reviews"].append({"state": "recorded", **evidence})
            elif event["action"] == "discussion" and event.get("recipient") in {"patient", "caregiver"}:
                if event["status"] == "completed":
                    if scope["whole"]:
                        report["patient_discussion"] = {"state": "recorded", **evidence}
                    else:
                        report["partial_discussions"].append({"state": "recorded", **evidence})
            elif event["action"] == "contact":
                patient_contact = (event.get("recipient") in {"patient", "caregiver"}
                                   or event.get("legacy") and event.get("recipient") == "unspecified"
                                   and re.search(r"\bresults? call\b", event["evidence_quote"], re.I))
                if event["status"] == "completed" and patient_contact:
                    report["result_contact"] = {"state": "recorded", **evidence}
                    report["result_contacts"].append({"state": "recorded", **evidence})
                elif (event["status"] == "planned" and scope["whole"]
                      and event.get("recipient") in {"patient", "caregiver", "unspecified"}
                      and evidence.get("contact_mode") == "message"
                      and _planned_report_action(event)
                      and report["result_contact"]["state"] == "not_recorded"):
                    report["result_contact"] = {"state": "scheduled", **evidence}
                elif event["status"] == "planned" and patient_contact and report["patient_discussion"]["state"] == "not_recorded":
                    report["patient_discussion"] = {"state": "scheduled", **evidence,
                        "scheduled_start": next((f.get("scheduled_start") for _, f in event["rows"] if f.get("scheduled_start")), None)}
        contact = report["result_contact"]
        if contact["state"] == "scheduled" and contact.get("contact_mode") == "message":
            # 计划发送的结果消息：之后确有一条复述同一结果的安全消息发给患者，就是那条消息已发出。
            planned_at = _stamp(contact.get("occurred_at") or contact.get("recorded_at") or report["time"])
            sent = [item for item in report["related_messages"]
                    if item.get("source_kind") == "patient_message" and not item.get("related_to_earlier_revision")
                    and _stamp(item.get("sent_at")) >= planned_at]
            if sent:
                message = sent[0]
                report["result_contact"] = {**contact, "state": "recorded", "status": "completed", "recipient": "patient",
                    "fulfilled_by_source_keys": message.get("source_keys", []),
                    "source_keys": list(dict.fromkeys([*contact.get("source_keys", []), *message.get("source_keys", [])])),
                    "fact_ids": sorted(set(contact.get("fact_ids", [])) | set(message.get("fact_ids", []))),
                    "occurred_at": message.get("sent_at"),
                    "patient_text": "A message about these results was sent to you."}
                report["result_contacts"].append(report["result_contact"])
        review, discussion = report["clinical_review"], report["patient_discussion"]
        report["review_summary_text"] = _review_summary(report)
        report["review_status"] = ("discussed" if discussion["state"] == "recorded" else
                                   "awaiting_contact" if report["result_contact"]["state"] == "scheduled" else
                                   "reviewed" if review["state"] == "recorded" else
                                   "awaiting_discussion" if discussion["state"] == "scheduled" else "not_recorded")
    # 同句在多个已提取事实上重复出现时，不让患者看到重复沟通卡。
    unique = {item["event_id"]: item for item in unresolved}
    discussions = {(tuple(item["source_keys"]), item["recipient"], tuple(item["evidence_quotes"]),
                    item.get("performer_role"), item.get("object_text"), item.get("occurred_at"), item.get("status"))
                   for item in unique.values() if item["action"] == "discussion"}
    unresolved = [item for item in unique.values() if not (item["action"] == "review" and
                  (tuple(item["source_keys"]), item["recipient"], tuple(item["evidence_quotes"]), item.get("performer_role"),
                   item.get("object_text"), item.get("occurred_at"), item.get("status")) in discussions)]
    return reports, unresolved


_MODALITY_WORDS = (
    ("xray", r"\bradiograph(?:y|ic)?\b|\bx-?rays?\b"),
    ("ultrasound", r"\bultrasound\b|\bsonograph"),
    ("mri", r"\bmri\b|\bmagnetic resonance\b"),
    ("ct", r"\bct\b|\bcomputed tomography\b"),
    ("culture", r"\bcultures?\b|\bisolate\b"),
    ("biopsy", r"\bbiops(?:y|ies)\b|\bhistolog"),
    ("ecg", r"\becg\b|\belectrocardiogra"),
)


def _modalities(text: str) -> set[str]:
    return {key for key, pattern in _MODALITY_WORDS if re.search(pattern, text or "", re.I)}


def _fold_named_recaps(reports: list[dict]) -> list[dict]:
    """病历里对已有报告的复述（会诊、出院小结写“X 光不能排除……”）挂到那份报告下，不再单独成卡。

    每条复述结果都要按检查类别（X 光、B 超、MRI、培养……）唯一对上一份同病程线、两天内更早的正式报告，
    且不与报告结果冲突；对不上的复述照旧单独显示。
    """
    formal = [report for report in reports if report.get("kind") == "formal_report"]
    if not formal:
        return reports

    def report_modalities(report):
        texts = [*_report_names(report), *(fact.get("activity_name") or "" for fact in report["result_facts"]),
                 *(fact.get("text") or "" for fact in report["result_facts"])]
        return _modalities(" ".join(texts))

    formal_modalities = {id(report): report_modalities(report) for report in formal}
    tracks = lambda report: {activity.get("track_id") for activity, _ in report.get("rows", [])}
    kept = []
    for report in reports:
        if report.get("kind") not in {"clinical_recap", "patient_message"} or not report.get("result_facts"):
            kept.append(report)
            continue
        targets: dict[int, tuple[dict, list]] = {}
        for fact in report["result_facts"]:
            wanted = _modalities(" ".join([fact.get("text") or "", fact.get("activity_name") or ""]))
            candidates = [item for item in formal if wanted and wanted & formal_modalities[id(item)]
                          and tracks(item) & tracks(report)
                          and 0 <= _stamp(report["time"]) - _stamp(item["time"]) <= 2 * 86400
                          and not any(_result_comparison(fact, other) == "conflict" or _panel_comparison(fact, other) == "conflict"
                                      for other in item["result_facts"])]
            if len(candidates) != 1:
                targets = {}
                break
            targets.setdefault(id(candidates[0]), (candidates[0], []))[1].append(fact)
        if not targets:
            kept.append(report)
            continue
        for target, facts in targets.values():
            rows = [(activity, fact) for activity, fact in report.get("rows", []) if fact in facts]
            ids = sorted({activity["id"] for activity, _ in rows})
            target["related_messages"].append({
                "message_id": "record-" + sha256(json.dumps([report.get("identity"), target["report_id"]], sort_keys=True, default=str).encode()).hexdigest()[:20],
                "source_kind": report["kind"], "source_keys": report["source_keys"],
                "fact_ids": sorted({fact["fact_id"] for fact in facts if fact.get("fact_id")}),
                "subject_fact_ids": [], "activity_id": ids[0] if len(ids) == 1 else None, "activity_ids": ids,
                "sent_at": report["time"],
                "patient_title": "Message about your test result" if report["kind"] == "patient_message" else "Result review in your care record",
                "text": " ".join(fact.get("text", "") for fact in facts),
                "patient_text": " ".join(dict.fromkeys(fact.get("patient_text") or fact.get("text", "") for fact in facts if fact.get("text"))),
                "text_kind": "result_excerpt", "association_basis": "named_test_recap"})
    return kept


def associate_reports(activities: list[dict], source_documents: dict | None = None,
                      retained_versions: list[dict] | None = None) -> list[dict]:
    """每条有据事件分别关联报告，旧字段继续提供给现有患者页面。"""
    return _fold_named_recaps(_resolve_report_events(activities, source_documents, retained_versions)[0])


def unresolved_report_events(activities: list[dict], source_documents: dict | None = None,
                             retained_versions: list[dict] | None = None) -> list[dict]:
    """保留已记录但未明确报告对象的沟通，不把未知写成“没发生”。"""
    return _resolve_report_events(activities, source_documents, retained_versions)[1]
