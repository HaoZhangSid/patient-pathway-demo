"""Source-bound display limits for mixed instructions and finite dose dates.

This is a derived view, never a rewrite of facts, orders or cached extraction.
Only small, independently meaningful clauses are split. Uncertain dates remain
dated context rather than acquiring an executable clock from receipt or today.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import re
from zoneinfo import ZoneInfo

VERSION = "temporal-instructions-1.1"
FINNISH = ZoneInfo("Europe/Helsinki")
MONTHS = {name.casefold(): i for i, name in enumerate(
    ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"), 1)}
DATE_RE = r"\d{1,2}\s+(?:" + "|".join(MONTHS) + r")(?:\s+\d{4})?"
RELATIVE_RE = re.compile(r"\btomorrow(?:\s+morning)?\b|\bthe following morning\b|\btoday\b", re.I)


def unique_instant(value):
    """A bare Helsinki clock must survive a fold-aware UTC round trip."""
    try:
        if "T" not in str(value):
            return None
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed
        candidates = {}
        for fold in (0, 1):
            aware = parsed.replace(tzinfo=FINNISH, fold=fold)
            utc = aware.astimezone(timezone.utc)
            if utc.astimezone(FINNISH).replace(tzinfo=None) == parsed:
                candidates[utc] = aware
        return next(iter(candidates.values())) if len(candidates) == 1 else None
    except (TypeError, ValueError):
        return None


def local_day(value):
    stamp = unique_instant(value)
    if stamp:
        return stamp.astimezone(FINNISH).date().isoformat()
    return str(value) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value or "")) else None


def _details(fact):
    return {re.sub(r"[^a-z]", "", row.get("name", "").casefold()): row.get("value")
            for row in fact.get("details", [])}


def _date_text(day):
    parsed = date.fromisoformat(day)
    return f"{parsed.day} {parsed.strftime('%B %Y')}"


def _parse_day(text, year):
    match = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]+)(?:\s+(\d{4}))?", text.strip(), re.I)
    if not match or match[2].casefold() not in MONTHS or not (match[3] or year):
        return None
    try:
        return date(int(match[3] or year), MONTHS[match[2].casefold()], int(match[1])).isoformat()
    except ValueError:
        return None


def _source(fact, documents):
    return (documents or {}).get(fact.get("source_key"), {})


def _quote(fact, source):
    fields = [str(source.get(field) or "") for field in ("content", "preparation")]
    evidence = [str(q) for q in fact.get("evidence_quotes", []) if q]
    # The exact fact text is preferred when it is itself a source fragment.
    candidates = [fact.get("text", ""), *evidence]
    if RELATIVE_RE.search(fact.get("text", "")):
        candidates.sort(key=lambda value: not bool(RELATIVE_RE.search(value)))
    match = next(((q, field) for q in candidates if q for field in fields if q in field), None)
    return match or (evidence[0] if evidence else fact.get("text", ""), fields[0] or fields[1])


def _anchor(fact, source, pool, quote):
    authored = source.get("authored_at") or fact.get("authored_at")
    clinical = source.get("clinical_time") or fact.get("clinical_time")
    original_context = "original_record_clinical_context" in str(source.get("clinical_time_meaning") or "")
    origin_day = (local_day(clinical) if original_context else local_day(authored)) or local_day(clinical)
    details = _details(fact)
    scheduled = source.get("scheduledStart") or details.get("scheduledstart") or fact.get("scheduled_start")
    if not scheduled:
        # Only the same source's arrangement supplies its planned day. A
        # rescheduled record elsewhere must not shift this old instruction.
        dates = {str(_details(other).get("scheduledstart")) for other in pool
                 if other.get("source_key") == fact.get("source_key")
                 and _details(other).get("scheduledstart")}
        if len(dates) == 1:
            scheduled = dates.pop()
    scheduled_day = local_day(scheduled)
    relative = RELATIVE_RE.search(quote)
    relative_day = None
    if relative and origin_day:
        relative_day = (date.fromisoformat(origin_day) + timedelta(
            days=0 if relative[0].casefold() == "today" else 1)).isoformat()
    conflict = bool(relative_day and scheduled_day and relative_day != scheduled_day)
    # An explicit source date is useful for standalone midnight/clock clauses;
    # a relative expression without an origin is never guessed from as_of.
    target = relative_day or scheduled_day or (origin_day if not relative else None)
    basis = {"source_key": fact.get("source_key"), "source_recorded_at": authored or clinical,
             "source_date": origin_day, "scheduled_date": scheduled_day,
             "relative_expression": relative[0] if relative else None,
             "anchor_field": "clinical_time" if original_context else "authored_at",
             "resolved_date": None if conflict else target,
             "precision": "date", "timezone": "Europe/Helsinki"}
    return (None if conflict else target), basis, conflict or bool(relative and not target)


def _preparation_completion(fact, pool, documents, as_of):
    """A repeated exact preparation can identify one completed parent event.

    Neither a shared ward, a procedure keyword nor the activity's aggregate
    status establishes this relationship. The arrangement must contain this
    exact preparation and point to a matching, actual completion source.
    """
    scope = fact.get("instruction_scope") or {}
    if scope.get("kind") != "event" or fact.get("fact_type") != "instruction" or fact.get("activity_type") == "medication":
        return None
    quotes = [q.strip() for q in fact.get("evidence_quotes", [])
              if isinstance(q, str) and len(q.strip()) >= 20
              and len(re.findall(r"\b\w+\b", q)) >= 4]
    reference = scope.get("reference_id")
    candidates = []
    possible = []
    origin_stamp = unique_instant(fact.get("authored_at"))

    def normalized_preparation(value):
        value = re.sub(r"\b(?:is|are|was|were)\s+(?:allowed|permitted)\b", " ", str(value), flags=re.I)
        return " ".join(re.findall(r"\w+", value.casefold()))

    def context_conflicts(other):
        return any(fact.get(key) and other.get(key) and fact[key] != other[key]
                   for key in ("encounter_id", "episode_id"))

    for parent in pool:
        if parent.get("fact_type") not in {"order", "appointment"} or parent.get("status") not in {"completed", "performed"}:
            continue
        if context_conflicts(parent):
            continue
        values = _details(parent)
        document = (documents or {}).get(parent.get("source_key"), {})
        preparation = document.get("preparation") or values.get("preparation")
        arrangement = document.get("arrangementId") or values.get("arrangementid")
        if not preparation or not arrangement:
            continue
        if reference and reference != arrangement:
            continue
        matched_quote = next((q for q in quotes
                              if q in preparation or normalized_preparation(q) in normalized_preparation(preparation)), None)
        if not matched_quote:
            continue
        identity, other_identity = fact.get("source_identity") or [], parent.get("source_identity") or []
        if len(identity) > 1 and len(other_identity) > 1 and identity[1] != other_identity[1]:
            continue
        now = unique_instant(as_of)
        parent_stamp = unique_instant(parent.get("authored_at"))
        if not now or not parent_stamp or parent_stamp > now or origin_stamp and parent_stamp < origin_stamp:
            continue
        possible.append((parent, arrangement))
        completion_key = document.get("completionSourceId") or values.get("completionsourceid")
        completion = (documents or {}).get(completion_key, {})
        content = str(document.get("content") or "")
        quote = document.get("completionQuote")
        if not quote and "Completion record:" in content:
            quote = content.split("Completion record:", 1)[1].strip()
        if not completion_key or not quote or quote not in str(completion.get("content") or ""):
            continue
        actual = [row for row in pool if row.get("source_key") == completion_key
                  and row.get("fact_type") == "procedure" and row.get("status") in {"performed", "completed"}
                  and not row.get("is_negated") and not row.get("is_historical")
                  and not context_conflicts(row)
                  and any(q in quote or quote in q for q in row.get("evidence_quotes", []) if q)]
        actual = [row for row in actual if (stamp := unique_instant(row.get("authored_at"))) and stamp <= now
                  and (not origin_stamp or stamp >= origin_stamp)]
        if actual:
            candidates.append((parent, actual[0], quote))
    possible_rows = [parent for parent, _ in possible]
    identities = {arrangement for _, arrangement in possible}
    if possible and (len(identities) != 1 or not candidates):
        return {"state": "unknown", "reason": "preparation_parent_completion_uncertain",
                "fact_ids": [row["fact_id"] for row in possible_rows],
                "source_keys": list(dict.fromkeys(row["source_key"] for row in possible_rows)),
                "evidence_quotes": [q for row in possible_rows for q in row.get("evidence_quotes", [])]}
    if not candidates:
        return None
    parent, completed, quote = max(candidates, key=lambda candidate: candidate[0].get("authored_at") or "")
    return {"state": "ended", "reason": "recorded_preparation_parent_completed",
            "fact_ids": [parent["fact_id"], completed["fact_id"]],
            "source_keys": [parent["source_key"], completed["source_key"]],
            "evidence_quotes": [quote], "parent_order_fact_id": parent["fact_id"]}


def _item(fact, source, quote, content, display_text, basis, **changes):
    start = content.find(quote) if quote else -1
    token = (fact.get("fact_id"), quote, start, changes.get("kind", "instruction"))
    result = {"item_id": "ti-" + sha256(repr(token).encode()).hexdigest()[:20],
              "parent_fact_id": fact.get("fact_id"), "source_key": fact.get("source_key"),
              "source_revision": fact.get("source_revision") or source.get("source_revision"),
              "source_recorded_at": source.get("authored_at") or fact.get("authored_at") or fact.get("clinical_time"),
              "exact_quote": quote, "quote_span": [start, start + len(quote)] if start >= 0 else None,
              "quote_field": ("preparation" if content and content == source.get("preparation") else "content") if start >= 0 else "fact_evidence",
              "display_text": display_text, "parent_scope": deepcopy(fact.get("instruction_scope") or {}),
              "starts_at": None, "ends_at": None, "valid_dates": [], "finite_occurrences": [],
              "time_basis": deepcopy(basis), "resolution_status": "resolved", "kind": "instruction"}
    result.update(changes)
    return result


def _absolute(text, target):
    if not target:
        return text
    def replace(match):
        suffix = " (morning)" if "morning" in match[0].casefold() else ""
        return _date_text(target) + suffix
    return RELATIVE_RE.sub(replace, text)


def _course(fact, pool, source):
    """Bind only the unique named prescription in this exact source revision.

    A shared drug name, episode or replaces-order link is insufficient. Every
    instruction's evidence must also occur in the supplied source document.
    """
    if fact.get("activity_type") != "medication" or fact.get("fact_type") != "instruction":
        return None
    content = str(source.get("content") or "")
    if not content or not any(q in content for q in fact.get("evidence_quotes", []) if q):
        return None
    candidates = [row for row in pool if row.get("source_key") == fact.get("source_key")
                  and row.get("source_revision") == fact.get("source_revision")
                  and row.get("source_identity") == fact.get("source_identity")
                  and row.get("fact_type") == "order" and _details(row).get("medication")]
    if len(candidates) != 1:
        return None
    order = candidates[0]
    scope = order.get("instruction_scope") or {}
    if scope.get("kind") != "time_window" or not scope.get("ends_at"):
        return None
    if not any(q in content for q in order.get("evidence_quotes", []) if q):
        return None
    return {"parent_order_fact_id": order.get("fact_id"), "source_key": order.get("source_key"),
            "source_revision": order.get("source_revision"), "starts_at": scope.get("starts_at"),
            "ends_at": scope.get("ends_at"), "evidence_quotes": deepcopy(order.get("evidence_quotes", [])),
            "basis": "unique_named_prescription_in_same_source_revision"}


def derive_items(fact, pool, source_documents=None):
    """Return None for unhandled facts; handled facts always retain source text."""
    if fact.get("fact_type") != "instruction":
        return None
    source = _source(fact, source_documents)
    quote, content = _quote(fact, source)
    text = fact.get("text", "")
    target, basis, ambiguous = _anchor(fact, source, pool, quote)
    course = _course(fact, pool, source)
    items = None
    # Split just this explicit conjunction: both clauses carry their own
    # subject, permission/negation and limit. Conditions/doses are not split.
    mixed = re.search(r"(?P<food>no solid food (?:is allowed )?from midnight)\s+and\s+(?P<water>clear water (?:is allowed|was permitted|is permitted) until (?P<clock>\d{1,2}:\d{2})(?: under [^.]+)?\.?)", quote, re.I)
    if (mixed and re.search(r"no solid food", text, re.I) and re.search(r"clear water", text, re.I)
            and not re.search(r"\bif\b|unless|\bdose\b", quote, re.I)
            and mixed.end() == len(quote.strip())):
        food, water = mixed["food"], mixed["water"]
        prefix = quote[:mixed.start()].strip()
        # Keep the source's preparation context, now with its source day.
        food_text = f"{_absolute(prefix, target)} {food}.".strip()
        water_text = water[0].upper() + water[1:]
        if target:
            water_text = re.sub(r"(until \d{1,2}:\d{2})", r"\1 on " + _date_text(target), water_text, count=1, flags=re.I)
        # The shared anaesthesia qualifier applies to both original clauses.
        qualifier = re.search(r"under [^.]+", water, re.I)
        if qualifier:
            food_text = food_text.rstrip(".") + " " + qualifier[0] + "."
        clock = unique_instant(f"{target}T{mixed['clock']}:00") if target else None
        items = [_item(fact, source, food, content, food_text, basis, kind="preparation", starts_at=target),
                 _item(fact, source, water, content, water_text, basis, kind="permission",
                       ends_at=clock.isoformat() if clock else None)]
        if ambiguous or not clock:
            for item in items:
                item["resolution_status"] = "needs_confirmation"
    elif (re.search(r"no solid food", text, re.I) and re.search(r"clear water.+until \d", text, re.I)):
        # Conditions, a trailing unsplit requirement or an unclear referent
        # must not survive as one currently executable mixed paragraph.
        items = [_item(fact, source, quote, content, _absolute(text, target), basis,
                       resolution_status="needs_confirmation")]
    elif RELATIVE_RE.search(text) or RELATIVE_RE.search(quote) and re.search(r"midnight|clear water|procedure", text, re.I):
        # Already extracted individual clauses retain their own recorded end.
        rewritten = _absolute(text, target)
        if target and re.search(r"from midnight", text, re.I) and not re.search(DATE_RE, rewritten, re.I):
            rewritten = rewritten.rstrip(".") + " (" + _date_text(target) + ")."
        items = [_item(fact, source, quote, content, rewritten, basis,
                       starts_at=target if target and re.search(r"no solid food.{0,25}from midnight", text, re.I) else None,
                       resolution_status="needs_confirmation" if ambiguous else "resolved")]
    # The source phrase, not a title such as 'first-day', proves a finite day.
    first = re.search(r"first (?:oral )?dose at (?P<first>\d{1,2}:\d{2}) on (?P<day>" + DATE_RE + r"),?\s*(?:then|followed by(?: a dose at)?)\s*(?P<second>\d{1,2}:\d{2})", quote, re.I)
    if first and re.search(r"first (?:oral )?dose", text, re.I):
        year = (local_day((course or {}).get("starts_at")) or basis.get("source_date") or "")[:4]
        day = _parse_day(first["day"], year)
        stamps = [unique_instant(f"{day}T{first[key]}:00") for key in ("first", "second")] if day else []
        # A third dose, condition or subsequent schedule in the same evidence
        # cannot be silently discarded by the two-occurrence grammar.
        complete = not quote[first.end():].strip(" ;.\n\r") and not re.search(r"\bif\b|unless", quote[:first.start()], re.I)
        valid = complete and len(stamps) == 2 and all(stamps)
        items = [_item(fact, source, first[0], content, _absolute(text, day),
                       {**basis, "resolved_date": day, "basis": "explicit_finite_source_doses"},
                       kind="finite_doses", valid_dates=[day] if day else [],
                       finite_occurrences=[stamp.isoformat() for stamp in stamps] if valid else [],
                       resolution_status="resolved" if valid else "needs_confirmation")]
    if items is None and course:
        items = [_item(fact, source, quote, content, text, basis, kind="prescription_instruction")]
    raw_scope = fact.get("instruction_scope") or {}
    if items is None and (raw_scope.get("ends_at") or raw_scope.get("starts_at")
                          and "T" in str(raw_scope["starts_at"]) and unique_instant(raw_scope["starts_at"]) is None):
        items = [_item(fact, source, quote, content, text, basis)]
    if items is None:
        return None
    if course:
        for item in items:
            item["prescription_scope"] = deepcopy(course)
    return items


def _state(item, parent, as_of):
    state, reason = parent.get("state", "unknown"), parent.get("reason", "scope_not_recorded")
    # A child cannot outlive its proven parent event/context.
    if state in {"ended", "upcoming"}:
        return state, reason
    if item.get("resolution_status") != "resolved":
        return "unknown", "temporal_source_needs_confirmation"
    now = unique_instant(as_of)
    now_day = local_day(as_of)
    course = item.get("prescription_scope") or {}
    for limits in (item.get("parent_scope") or {}, course, item):
        start, end = limits.get("starts_at"), limits.get("ends_at")
        for value, before in ((start, True), (end, False)):
            if not value:
                continue
            stamp = unique_instant(value)
            day = local_day(value)
            if "T" in str(value) and stamp is None:
                return "unknown", "temporal_clock_not_unique"
            if stamp and now:
                outside = now < stamp if before else now > stamp
            elif day and now_day:
                outside = now_day < day if before else now_day > day
            else:
                return "unknown", "temporal_precision_uncertain"
            if outside:
                return ("upcoming", "source_temporal_window_not_started") if before else ("ended", "source_temporal_window_ended")
    dates = item.get("valid_dates") or []
    if dates and now_day:
        if now_day < min(dates):
            return "upcoming", "finite_source_date_not_started"
        if now_day > max(dates):
            return "ended", "finite_source_date_ended"
    # A confirmed prescription gives its own recorded limits to instructions
    # with otherwise unknown scope; never upgrades a recorded condition.
    if (state == "unknown" and course
            and item.get("parent_scope", {}).get("context_basis") != "unresolved"
            and not item.get("parent_scope", {}).get("condition")):
        return "current", "within_same_prescription_course"
    return state, reason


def annotate_temporal(activities, pool, as_of, source_documents=None):
    for activity in activities:
        activity.pop("temporal_instructions", None)
        activity.pop("relative_fact_copy", None)
        for fact in activity.get("facts", []):
            # Recorded plans also contain relative dates. This copy is kept
            # separate: a plain-language date never changes their eligibility.
            if fact.get("fact_type") != "instruction" and RELATIVE_RE.search(fact.get("text", "")):
                source = _source(fact, source_documents)
                quote, content = _quote(fact, source)
                target, basis, ambiguous = _anchor(fact, source, pool, quote)
                if target and not ambiguous:
                    activity.setdefault("relative_fact_copy", {})[fact["fact_id"]] = _item(
                        fact, source, quote, content, _absolute(fact["text"], target), basis,
                        kind="recorded_plan_date", affects_applicability=False)
            items = derive_items(fact, pool, source_documents)
            parent = activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {})
            completion = _preparation_completion(fact, pool, source_documents, as_of)
            if completion:
                parent.update(completion)
            if items is None:
                continue
            for item in items:
                item["inherited_scope_state"] = parent.get("state", "unknown")
                if completion:
                    item["parent_completion"] = deepcopy(completion)
                item["state"], item["reason"] = _state(item, parent, as_of)
            bundle = {"resolved": True, "version": VERSION, "items": items,
                      "current_lines": [item["display_text"] for item in items if item["state"] == "current"],
                      "context_items": [deepcopy(item) for item in items if item["state"] != "current"]}
            activity.setdefault("temporal_instructions", {})[fact["fact_id"]] = bundle
            order = {"current": 0, "conditional": 1, "upcoming": 2, "unknown": 3, "ended": 4}
            chosen = min(items, key=lambda item: order.get(item["state"], 3))
            if parent:
                parent.update(state=chosen["state"], reason=chosen["reason"],
                              temporal_item_ids=[item["item_id"] for item in items])


def temporal_fact_lines(activity, fact, states=("current",)):
    """None means legacy/unhandled; [] explicitly means no current text."""
    bundle = activity.get("temporal_instructions", {}).get(fact.get("fact_id"))
    if bundle is None:
        return None
    return list(dict.fromkeys(item["display_text"] for item in bundle["items"] if item["state"] in states))


def temporal_context(activity):
    return [deepcopy(item) for bundle in activity.get("temporal_instructions", {}).values()
            for item in bundle.get("context_items", [])]
