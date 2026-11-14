"""Local patient contact requests backed by explicit published care instructions.

These are product interaction events. They never become clinical source facts,
place telephone calls, or send a request to an external endpoint.
"""
from __future__ import annotations

import re


_ROUTES = (
    {
        "route_id": "health-centre-nurse",
        "label": "Request a nurse callback",
        "service_name": "Health centre nurse",
        "tracks": {"respiratory", "general"},
        "pattern": r"\bhealth[ -]centre[ -]nurse[ -](?:callback|call-back)\b",
    },
    {
        "route_id": "diabetes-nurse",
        "label": "Request a diabetes-nurse callback",
        "service_name": "Diabetes nurse",
        "tracks": {"diabetes", "general"},
        "pattern": r"\bdiabetes[ -]nurse[ -](?:callback|call-back)\b",
    },
    {
        "route_id": "wound-nurse",
        "label": "Request a wound-nurse callback",
        "service_name": "Wound clinic nurse",
        "tracks": {"foot", "general"},
        "pattern": r"\bwound[ -]nurse[ -](?:callback|call-back)\b",
    },
)


def _published_keys(value) -> set[str]:
    if isinstance(value, dict) and "source_state" in value:
        # This list is the exact source revision set used to build the
        # published projection. Change histories can also mention superseded
        # sources and must not re-enable a withdrawn contact option.
        current = value.get("source_state", {}).get("current_keys")
        if isinstance(current, list):
            return {key for key in current if isinstance(key, str)}
    keys: set[str] = set()
    if isinstance(value, dict):
        for name, item in value.items():
            if name in {"source_key", "sourceKey"} and isinstance(item, str):
                keys.add(item)
            elif name in {"source_keys", "sourceKeys", "current_keys"} and isinstance(item, list):
                keys.update(key for key in item if isinstance(key, str))
            elif name == "source_operations" and isinstance(item, dict):
                keys.update(item)
            keys.update(_published_keys(item))
    elif isinstance(value, list):
        for item in value:
            keys.update(_published_keys(item))
    return keys


def published_contact_routes(view: dict | None, sources: list[dict]) -> list[dict]:
    """Offer only named callback actions supported by the published source set.

    Do not use the fixture's expected pathways, unpublished source revisions,
    browser-submitted destinations, or example.invalid URLs as instructions.
    A pending correction must not replace the currently published source.
    """
    if not view:
        return []
    keys = _published_keys(view)
    sources = [source for source in sources if source.get("key") in keys and source.get("operation") != "retract"]
    offered = []
    for route in _ROUTES:
        matched = []
        hours = None
        for source in sources:
            payload = source.get("sourcePayload", {})
            # Callback availability must be stated by a care source, never by
            # an arbitrary patient-entered note or knowledge link.
            text = "\n".join(str(payload.get(key) or "") for key in ("content", "preparation", "contactRoute"))
            role = source.get("authorRole", source.get("author_role", ""))
            if not re.search(r"nurse|physician|practitioner|doctor|clinician|midwife|care[- ]coord|physiotherapist", role, re.I):
                continue
            statements = re.split(r"(?<=[.!?;])\s+|\n", text)
            support = [statement for statement in statements if re.search(route["pattern"], statement, re.I)]
            if not support:
                continue
            if any(re.search(r"do not use|don't use|must not|cannot use|no longer|not available|unavailable|withdrawn|disabled|not offered", statement, re.I) for statement in support):
                continue
            if not any(re.search(r"\b(?:use|request|can|available|provided)\b", statement, re.I) for statement in support):
                continue
            matched.append(source["key"])
            window = re.search(r"\bweekdays\s+(\d{2}:\d{2})\s*[-–]\s*(\d{2}:\d{2})", text, re.I)
            if window:
                hours = f"Weekdays {window[1]}–{window[2]}"
        if matched:
            offered.append({
                "route_id": route["route_id"],
                "label": route["label"],
                "service_name": route["service_name"],
                "hours": hours,
                "source_keys": sorted(set(matched)),
            })
    return offered


def validate_contact_request(view: dict | None, sources: list[dict], route_id: str, activity_id: str | None = None) -> dict:
    route = next((item for item in published_contact_routes(view, sources) if item["route_id"] == route_id), None)
    if not route:
        raise ValueError("This contact option is not available in the published care information.")
    if activity_id:
        activity = next((activity for track in (view or {}).get("tracks", []) for activity in track.get("activities", []) if activity.get("id") == activity_id), None)
        if not activity:
            raise ValueError("Choose a step that is visible in your current care pathway.")
        allowed = next(item["tracks"] for item in _ROUTES if item["route_id"] == route_id)
        if activity.get("track_id") not in allowed:
            raise ValueError("This contact service does not match the selected part of your care.")
    return route


def published_urgent_contacts(view: dict | None, sources: list[dict]) -> list[dict]:
    """Expose emergency numbers only when the published care source names them.

    The label comes from the explicit purpose in the same source statement,
    rather than a client-side assumption about every Finnish phone number.
    """
    if not view:
        return []
    keys = _published_keys(view)
    definitions = (
        ("116117", "Urgent medical advice", r"urgent|medical advice|medical helpline"),
        ("112", "Life-threatening emergency", r"life[- ]threatening|emergency"),
    )
    supported: dict[str, set[str]] = {number: set() for number, _, _ in definitions}
    for source in sources:
        if source.get("key") not in keys or source.get("operation") == "retract":
            continue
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
