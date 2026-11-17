"""Durable source revisions and atomic publication for the pathway generator.

Revision labels are opaque identifiers. Only explicit predecessor edges establish
which revision supersedes another; arrival order never does.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid

from .models import SourceEnvelope


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _timestamp(value: str) -> None:
    if datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() is None:
        raise ValueError("received_at must include a UTC offset")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _notification_activities(view: dict | None) -> dict[str, dict]:
    """Index activities without using the patient summary update cache."""
    return {
        activity.get("id"): activity
        for track in (view or {}).get("tracks", [])
        for activity in track.get("activities", [])
        if activity.get("id")
    }


def _notification_facts(activity: dict | None) -> list[dict]:
    return list((activity or {}).get("facts", []))


def _notification_source_refs(detail: dict, activity: dict | None) -> list[str]:
    refs: list[str] = []
    for value in detail.get("source_keys", []):
        if value and value not in refs:
            refs.append(value)
    for evidence in detail.get("evidence", []):
        for value in evidence.get("source_keys", []):
            if value and value not in refs:
                refs.append(value)
    for value in (activity or {}).get("source_keys", []):
        if value and value not in refs:
            refs.append(value)
    for fact in _notification_facts(activity):
        value = fact.get("source_key")
        if value and value not in refs:
            refs.append(value)
    return refs


def _notification_activity_diff(previous: dict | None, current: dict) -> list[dict]:
    """Fallback diff for legacy snapshots whose patient_delta has no details."""
    before = _notification_activities(previous)
    after = _notification_activities(current)
    details = []
    for kind, ids in (("added", sorted(set(after) - set(before))),
                      ("updated", sorted(set(after) & set(before))),
                      ("removed", sorted(set(before) - set(after)))):
        for activity_id in ids:
            old = before.get(activity_id)
            new = after.get(activity_id)
            if kind == "updated":
                old_fingerprint = _digest({key: value for key, value in (old or {}).items()
                                            if key not in {"history", "patient_display"}})
                new_fingerprint = _digest({key: value for key, value in (new or {}).items()
                                            if key not in {"history", "patient_display"}})
                if old_fingerprint == new_fingerprint:
                    continue
            activity = new or old or {}
            facts = _notification_facts(activity)
            evidence = [{"text": fact.get("text"),
                         "source_keys": [fact.get("source_key")] if fact.get("source_key") else [],
                         "quotes": fact.get("evidence_quotes", [])}
                        for fact in facts]
            details.append({"type": kind, "id": activity_id,
                            "title": activity.get("title", activity_id),
                            "status": activity.get("status"), "evidence": evidence,
                            "source_keys": _notification_source_refs({}, activity),
                            "previous": old, "current": new})
    return details


def _notification_kind(detail: dict, activity: dict, source_operations: dict[str, str]) -> tuple[str, str]:
    facts = _notification_facts(activity)
    fact_types = {fact.get("fact_type") for fact in facts}
    activity_type = activity.get("activity_type")
    if "appointment" in fact_types or activity_type == "appointment":
        kind = "appointment"
    elif "result" in fact_types or activity_type == "test" or any(fact.get("report_events") for fact in facts):
        kind = "result"
    elif "communication" in fact_types or activity_type in {"communication", "contact"}:
        kind = "message"
    elif fact_types & {"instruction", "procedure", "medication", "care_transition", "administration", "work_plan"} \
            or activity_type in {"care", "procedure", "medication"}:
        kind = "care"
    else:
        kind = "message" if activity_type == "contact" else "care"
    operations = {source_operations.get(key) for key in detail.get("source_keys", [])}
    if kind not in {"appointment", "message"} and operations & {"correct", "amend", "retract", "stop", "cancel"}:
        kind = "correction"
    if detail.get("type") == "removed":
        kind = "correction"
    return kind, activity_type or ""


def _notification_target(kind: str, activity: dict, activity_type: str) -> tuple[str, str] | None:
    facts = _notification_facts(activity)
    if not activity.get("id"):
        return None
    if kind == "result":
        route = "reports"
    elif kind == "appointment":
        route = "appointments"
    elif kind == "care":
        route = "care"
    elif kind == "message":
        route = "contact"
    else:
        route = "history"
    identity = None
    for key in ("report_id", "reportId"):
        if activity.get(key):
            identity = activity[key]
            break
    for fact in facts:
        if identity:
            break
        if fact.get("explicit_id"):
            identity = fact["explicit_id"]
            break
        for report_event in fact.get("report_events", []):
            # report_reference often names the source document, not the
            # patient-facing report identity. Only use an explicit report id;
            # otherwise the activity id below is the safe association key.
            identity = report_event.get("report_id") or report_event.get("reportId")
            if identity:
                break
        if identity:
            break
    return route, str(identity or activity["id"])


def _notification_text(detail: dict, activity: dict, kind: str) -> tuple[str, str]:
    title_base = (activity.get("patient_display") or {}).get("patient_title") or activity.get("title") \
        or detail.get("title") or activity.get("id") or "Updated care information"
    body = (activity.get("patient_display") or {}).get("patient_text") or activity.get("patient_explanation") \
        or activity.get("text")
    if not body:
        for fact in _notification_facts(activity):
            body = fact.get("patient_text") or fact.get("text")
            if body:
                break
    body = body or next((item.get("text") for item in detail.get("evidence", []) if item.get("text")), None)
    body = body or "The published care information has changed."
    prefixes = {"result": "New test result", "appointment": "Appointment updated",
                "care": "Care instructions updated", "message": "Message from your care team",
                "correction": "Care information corrected"}
    title = f"{prefixes.get(kind, 'New information')}: {title_base}"
    return title, str(body)


def _notification_candidates(previous: dict | None, current: dict, source_operations: dict[str, str]) -> list[dict]:
    delta = (current.get("last_update") or {}).get("patient_delta") or {}
    details = delta.get("change_details") or []
    if not details:
        details = _notification_activity_diff(previous, current)
    current_activities = _notification_activities(current)
    previous_activities = _notification_activities(previous)
    candidates = []
    for detail in details:
        activity_id = detail.get("id")
        activity = current_activities.get(activity_id) or previous_activities.get(activity_id)
        if not activity or not activity_id:
            continue
        source_refs = _notification_source_refs(detail, activity)
        # A notification without a source-backed target cannot be explained to a patient.
        if not source_refs:
            continue
        kind, activity_type = _notification_kind(detail, activity, source_operations)
        target = _notification_target(kind, activity, activity_type)
        if target is None:
            continue
        title, body = _notification_text(detail, activity, kind)
        facts = _notification_facts(activity)
        patient_action = any(fact.get("patient_action") is True for fact in facts)
        priority = "action_needed" if patient_action or kind in {"appointment", "correction"} else "routine"
        occurred_at = next((fact.get(key) for fact in facts for key in
                            ("occurred_at", "clinical_time", "scheduled_start", "performed_start")
                            if fact.get(key)), None)
        event_id = str(activity_id)
        content = {"event_id": event_id, "kind": kind, "title": title, "body": body,
                   "target_route": target[0], "target_identity": target[1]}
        candidates.append({"event_id": event_id, "kind": kind, "priority": priority,
                           "title": title, "body": body,
                           "action_label": {"reports": "View test result", "appointments": "View appointment",
                                             "care": "View care information", "contact": "View message",
                                             "history": "View details"}[target[0]],
                           "target_route": target[0], "target_identity": target[1],
                           "occurred_at": occurred_at, "source_refs": source_refs,
                           "content_digest": _digest(content),
                           "supersedes_event_id": event_id})
    # A single publication may contain many ordinary care activities. Showing
    # one unread item for every activity would make the notification centre
    # unusable, especially when a first diabetes pathway is shared. Keep
    # independent results, appointment changes and actions visible, and fold
    # routine care changes from this publication into one traceable summary.
    routine = [item for item in candidates if item["kind"] == "care" and item["priority"] == "routine"]
    if len(routine) > 2:
        source_refs = sorted({key for item in routine for key in item["source_refs"]})
        occurred_at = max((item.get("occurred_at") or "" for item in routine), default=None) or None
        grouped = {
            "event_id": "publication-care-" + _digest(sorted(item["event_id"] for item in routine))[:24],
            "kind": "care",
            "priority": "routine",
            "title": "Your care information was updated",
            "body": f"{len(routine)} care steps were added or updated. Open your care history to see what was recorded.",
            "action_label": "View care history",
            "target_route": "history",
            "target_identity": "publication-care-" + _digest(sorted(item["event_id"] for item in routine))[:24],
            "occurred_at": occurred_at,
            "source_refs": source_refs,
        }
        grouped["content_digest"] = _digest({key: grouped[key] for key in ("event_id", "kind", "title", "body", "target_route", "target_identity")})
        candidates = [item for item in candidates if item not in routine]
        candidates.append(grouped)
    return candidates


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._keeper = None
        self._uri = self.path == ":memory:"
        if self._uri:
            # Separate operation connections must still see the same in-memory DB.
            self.path = f"file:pathway-{uuid.uuid4().hex}?mode=memory&cache=shared"
            self._keeper = self._connect(check_same_thread=False)
        else:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS patients (
                    patient_id TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0,
                    history_completeness TEXT NOT NULL DEFAULT 'full',
                    view_json TEXT, view_revision INTEGER,
                    published_view_json TEXT, published_revision INTEGER,
                    published_proposal_id TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bindings (
                    system_id TEXT NOT NULL, source_patient_id TEXT NOT NULL,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    PRIMARY KEY (system_id, source_patient_id)
                );
                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    system_id TEXT NOT NULL, source_patient_id TEXT NOT NULL,
                    record_id TEXT NOT NULL, revision_id TEXT NOT NULL,
                    predecessor_id TEXT, source_key TEXT NOT NULL,
                    operation TEXT NOT NULL, envelope_json TEXT NOT NULL,
                    payload_digest TEXT NOT NULL, metadata_digest TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    UNIQUE (patient_id, system_id, source_patient_id, record_id, revision_id),
                    UNIQUE (patient_id, source_key)
                );
                CREATE TABLE IF NOT EXISTS aliases (
                    patient_id TEXT NOT NULL, source_key TEXT NOT NULL,
                    source_id INTEGER NOT NULL REFERENCES sources(id),
                    PRIMARY KEY (patient_id, source_key)
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    patient_id TEXT NOT NULL, delivery_id TEXT NOT NULL,
                    body_digest TEXT NOT NULL, request_json TEXT NOT NULL,
                    result_json TEXT NOT NULL, received_at TEXT NOT NULL,
                    PRIMARY KEY (patient_id, delivery_id)
                );
                CREATE TABLE IF NOT EXISTS delivery_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, patient_id TEXT NOT NULL,
                    delivery_id TEXT NOT NULL, received_at TEXT NOT NULL,
                    request_json TEXT NOT NULL, result_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_runs (
                    patient_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    scenario_id TEXT,
                    next_delivery_index INTEGER NOT NULL DEFAULT 0,
                    inflight_delivery_index INTEGER,
                    phase TEXT NOT NULL DEFAULT 'idle',
                    error TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS demo_step_receipts (
                    patient_id TEXT NOT NULL, run_id TEXT NOT NULL, step_index INTEGER NOT NULL,
                    receipt_json TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY (patient_id,run_id,step_index)
                );
                CREATE TABLE IF NOT EXISTS persistent_issues (
                    patient_id TEXT NOT NULL, issue_digest TEXT NOT NULL,
                    issue_json TEXT NOT NULL, PRIMARY KEY (patient_id, issue_digest)
                );
                CREATE TABLE IF NOT EXISTS extraction_cache (
                    cache_key TEXT PRIMARY KEY, extraction_json TEXT NOT NULL,
                    metrics_json TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_extractions (
                    patient_id TEXT NOT NULL, source_key TEXT NOT NULL,
                    cache_key TEXT NOT NULL, PRIMARY KEY (patient_id, source_key)
                );
                CREATE TABLE IF NOT EXISTS calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, patient_id TEXT,
                    metrics_json TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS patient_contact_requests (
                    request_id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    route_id TEXT NOT NULL,
                    service_name TEXT NOT NULL,
                    activity_id TEXT,
                    message TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'requested',
                    source_keys_json TEXT NOT NULL,
                    report_context_json TEXT,
                    medication_context_json TEXT,
                    created_at TEXT NOT NULL,
                    handled_at TEXT
                );
                CREATE TABLE IF NOT EXISTS view_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    revision INTEGER NOT NULL, view_json TEXT NOT NULL,
                    saved_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pathway_proposals (
                    proposal_id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    source_revision INTEGER NOT NULL,
                    base_published_revision INTEGER,
                    view_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    decided_at TEXT,
                    decision_note TEXT,
                    reviewer TEXT
                );
                CREATE TABLE IF NOT EXISTS published_view_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    source_revision INTEGER NOT NULL,
                    proposal_id TEXT NOT NULL,
                    view_json TEXT NOT NULL,
                    published_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS proposal_edits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    proposal_id TEXT NOT NULL REFERENCES pathway_proposals(proposal_id),
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    activity_id TEXT NOT NULL,
                    field TEXT NOT NULL DEFAULT 'title',
                    old_title TEXT NOT NULL,
                    new_title TEXT NOT NULL,
                    source_quote TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    editor TEXT NOT NULL,
                    edited_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS patient_notifications (
                    notification_id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    kind TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    action_label TEXT NOT NULL,
                    publication_id TEXT NOT NULL,
                    publication_version,
                    event_id TEXT NOT NULL,
                    target_route TEXT NOT NULL,
                    target_identity TEXT NOT NULL,
                    occurred_at TEXT,
                    available_at TEXT NOT NULL,
                    source_refs_json TEXT NOT NULL,
                    supersedes_id TEXT,
                    audience TEXT NOT NULL DEFAULT 'patient',
                    content_digest TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(patient_id, event_id, content_digest)
                );
                CREATE TABLE IF NOT EXISTS patient_notification_reads (
                    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
                    notification_id TEXT NOT NULL REFERENCES patient_notifications(notification_id),
                    read_at TEXT NOT NULL,
                    PRIMARY KEY(patient_id, notification_id)
                );
                CREATE INDEX IF NOT EXISTS source_patient ON sources(patient_id);
                CREATE INDEX IF NOT EXISTS call_patient ON calls(patient_id);
                CREATE INDEX IF NOT EXISTS contact_patient ON patient_contact_requests(patient_id, created_at);
                CREATE INDEX IF NOT EXISTS snapshot_patient ON view_snapshots(patient_id);
                CREATE INDEX IF NOT EXISTS proposal_patient ON pathway_proposals(patient_id, status, created_at);
                CREATE INDEX IF NOT EXISTS published_snapshot_patient ON published_view_snapshots(patient_id, id);
                CREATE INDEX IF NOT EXISTS notification_patient ON patient_notifications(patient_id, available_at DESC);
                CREATE INDEX IF NOT EXISTS notification_reads_patient ON patient_notification_reads(patient_id, read_at);
            """)
            patient_columns = {row[1] for row in db.execute("PRAGMA table_info(patients)")}
            for name, declaration in (
                ("published_view_json", "TEXT"),
                ("published_revision", "INTEGER"),
                ("published_proposal_id", "TEXT"),
            ):
                if name not in patient_columns:
                    db.execute(f"ALTER TABLE patients ADD COLUMN {name} {declaration}")
            proposal_columns = {row[1] for row in db.execute("PRAGMA table_info(pathway_proposals)")}
            if "reviewer" not in proposal_columns:
                db.execute("ALTER TABLE pathway_proposals ADD COLUMN reviewer TEXT")
            contact_columns = {row[1] for row in db.execute("PRAGMA table_info(patient_contact_requests)")}
            if "report_context_json" not in contact_columns:
                db.execute("ALTER TABLE patient_contact_requests ADD COLUMN report_context_json TEXT")
            if "medication_context_json" not in contact_columns:
                db.execute("ALTER TABLE patient_contact_requests ADD COLUMN medication_context_json TEXT")
            edit_columns = {row[1] for row in db.execute("PRAGMA table_info(proposal_edits)")}
            if "field" not in edit_columns:
                db.execute("ALTER TABLE proposal_edits ADD COLUMN field TEXT NOT NULL DEFAULT 'title'")
            if "note" not in edit_columns:
                db.execute("ALTER TABLE proposal_edits ADD COLUMN note TEXT NOT NULL DEFAULT ''")
            demo_columns = {row[1] for row in db.execute("PRAGMA table_info(demo_runs)")}
            for name in ("queue_version", "queue_fingerprint", "inflight_attempt_id"):
                if name not in demo_columns:
                    db.execute(f"ALTER TABLE demo_runs ADD COLUMN {name} TEXT")

    def _connect(self, *, check_same_thread=True):
        db = sqlite3.connect(self.path, timeout=30, uri=self._uri, check_same_thread=check_same_thread)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=30000")
        if not self._uri:
            db.execute("PRAGMA journal_mode=WAL")
        return db

    @contextmanager
    def _transaction(self):
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @contextmanager
    def _read(self):
        db = self._connect()
        try:
            # Multiple reads used to compute heads/issues share one snapshot.
            db.execute("BEGIN")
            yield db
        finally:
            db.close()

    @staticmethod
    def _ensure_patient(db, patient_id):
        if not patient_id:
            raise ValueError("patient_id must not be empty")
        now = _now()
        db.execute("INSERT OR IGNORE INTO patients(patient_id,created_at,updated_at) VALUES(?,?,?)", (patient_id, now, now))

    def bind_patients(self, patient_id: str, bindings: list[dict]) -> None:
        """Add explicit mappings atomically; an established mapping is immutable."""
        with self._transaction() as db:
            self._ensure_patient(db, patient_id)
            for binding in bindings:
                if hasattr(binding, "model_dump"):
                    binding = binding.model_dump()
                target = binding.get("patientId", patient_id)
                if target != patient_id:
                    raise ValueError("A patient binding must name the requested patient")
                system = binding["systemId"]
                source_patient = binding["sourcePatientId"]
                if not system or not source_patient:
                    raise ValueError("Source patient identity must not be empty")
                old = db.execute("SELECT patient_id FROM bindings WHERE system_id=? AND source_patient_id=?", (system, source_patient)).fetchone()
                if old and old["patient_id"] != patient_id:
                    raise ValueError("Source patient identity is already bound to another patient")
                db.execute("INSERT OR IGNORE INTO bindings VALUES(?,?,?)", (system, source_patient, patient_id))

    @staticmethod
    def _rows(db, patient_id):
        return list(db.execute("SELECT * FROM sources WHERE patient_id=? ORDER BY id", (patient_id,)))

    @staticmethod
    def _heads(rows):
        groups = defaultdict(list)
        for row in rows:
            groups[(row["system_id"], row["source_patient_id"], row["record_id"])].append(row)
        heads = []
        for group in groups.values():
            replaced = {row["predecessor_id"] for row in group if row["predecessor_id"]}
            heads.extend(row for row in group if row["revision_id"] not in replaced)
        return heads, groups

    @classmethod
    def _issues(cls, db, patient_id):
        rows = cls._rows(db, patient_id)
        heads, groups = cls._heads(rows)
        issues = [json.loads(row[0]) for row in db.execute("SELECT issue_json FROM persistent_issues WHERE patient_id=?", (patient_id,))]
        for identity, group in groups.items():
            versions = {row["revision_id"] for row in group}
            current = [row for row in heads if (row["system_id"], row["source_patient_id"], row["record_id"]) == identity]
            for row in group:
                if row["predecessor_id"] and row["predecessor_id"] not in versions:
                    issues.append({"code": "missing_predecessor", "source_key": row["source_key"], "revision_id": row["predecessor_id"], "message": "The identified predecessor revision has not been received."})
            if len(current) > 1:
                issues.append({"code": "revision_branch_conflict", "source_keys": sorted(row["source_key"] for row in current), "identity": list(identity), "message": "Several revision heads exist; source authority has not resolved them."})
        aliases = {row["source_key"]: row["source_id"] for row in db.execute("SELECT source_key,source_id FROM aliases WHERE patient_id=?", (patient_id,))}
        by_id = {row["id"]: row for row in rows}
        head_ids = {row["id"] for row in heads if row["operation"] != "retract"}
        for row in heads:
            if row["operation"] == "retract":
                continue
            envelope = json.loads(row["envelope_json"])
            for link in envelope["links"]:
                relation = link.get("relation", "")
                key = link.get("recordKey", link.get("sourceKey", link.get("targetKey")))
                if not key or relation not in {"requires", "disagrees-with", "forwarded-from"}:
                    continue
                target_id = aliases.get(key)
                if target_id is None:
                    issues.append({"code": "missing_reference", "source_key": row["source_key"], "target_key": key, "relation": relation, "message": "The explicitly linked source has not been received."})
                elif relation == "requires" and target_id not in head_ids:
                    target = by_id[target_id]
                    group = groups[(target["system_id"], target["source_patient_id"], target["record_id"])]
                    if not any(item["id"] in head_ids for item in group):
                        issues.append({"code": "inactive_reference", "source_key": row["source_key"], "target_key": key, "relation": relation, "message": "The required source is withdrawn and supplies no current support."})
                elif relation == "disagrees-with":
                    issues.append({"code": "source_disagreement", "source_key": row["source_key"], "target_key": key, "message": "The source explicitly records unresolved disagreement."})
        patient = db.execute("SELECT history_completeness FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        if patient and patient[0] == "latest_only":
            issues.append({"code": "history_incomplete", "message": "Only the latest available source history was imported; earlier knowledge states are unavailable."})
        unique = {_json(issue): issue for issue in issues}
        return [unique[key] for key in sorted(unique)]

    @staticmethod
    def _remember_issue(db, patient_id, issue):
        db.execute("INSERT OR IGNORE INTO persistent_issues VALUES(?,?,?)", (patient_id, _digest(issue), _json(issue)))

    @staticmethod
    def _lineage_cycle(rows, revision, predecessor):
        parents = {row["revision_id"]: row["predecessor_id"] for row in rows}
        parents[revision] = predecessor
        cursor, seen = revision, set()
        while cursor is not None and cursor in parents:
            if cursor in seen:
                return True
            seen.add(cursor)
            cursor = parents[cursor]
        return False

    def ingest(self, patient_id: str, delivery_id: str, received_at: str,
               sources: list[SourceEnvelope], mode: str = "incremental",
               history_completeness: str = "full", preserve_view: bool = False,
               processing_context: dict | None = None) -> dict:
        _timestamp(received_at)
        if not delivery_id:
            raise ValueError("delivery_id must not be empty")
        if mode not in {"incremental", "historical_import"} or history_completeness not in {"full", "latest_only"}:
            raise ValueError("Unknown import mode or history completeness")
        envelopes = [source if isinstance(source, SourceEnvelope) else SourceEnvelope.model_validate(source) for source in sources]
        body = {"received_at": received_at, "sources": [source.model_dump(mode="json") for source in envelopes], "mode": mode, "history_completeness": history_completeness}
        body_json, body_digest = _json(body), _digest(body)
        with self._transaction() as db:
            self._ensure_patient(db, patient_id)
            context = dict(processing_context or {})
            attempt_id = context.get("attempt_id") or str(uuid.uuid4())
            if context.get("run_id"):
                run = db.execute("SELECT * FROM demo_runs WHERE patient_id=?", (patient_id,)).fetchone()
                if (not run or run["run_id"] != context["run_id"]
                        or run["inflight_delivery_index"] != context.get("step_index")
                        or run["inflight_attempt_id"] != attempt_id):
                    raise ValueError("This processing attempt no longer owns the demo step.")
            if self._processing_attempt_db(db, patient_id, attempt_id):
                raise ValueError("A processing attempt cannot be reused; retry with a new attempt identity.")
            baseline = self._published_ref_db(db, patient_id)
            started_at = _now()
            before_issues = self._issues(db, patient_id)
            previous = db.execute("SELECT * FROM deliveries WHERE patient_id=? AND delivery_id=?", (patient_id, delivery_id)).fetchone()
            accepted, duplicate, rejected = [], [], []
            if previous:
                if previous["body_digest"] == body_digest:
                    old_result = json.loads(previous["result_json"])
                    duplicate = old_result["accepted_keys"] + old_result["duplicate_keys"]
                    rejected = old_result["rejected_keys"]
                else:
                    rejected = [source.key for source in envelopes]
                    self._remember_issue(db, patient_id, {"code": "delivery_payload_conflict", "delivery_id": delivery_id, "message": "One delivery identity was reused with a different body; the body was rejected."})
            else:
                for source in envelopes:
                    identity = source.identity
                    bound = db.execute("SELECT patient_id FROM bindings WHERE system_id=? AND source_patient_id=?", (identity.systemId, identity.sourcePatientId)).fetchone()
                    issue = None
                    if not bound or bound[0] != patient_id:
                        issue = {"code": "unmapped_patient", "source_key": source.key, "message": "The source patient is not explicitly bound to this patient."}
                    data = source.model_dump(mode="json")
                    payload_digest = _digest(source.sourcePayload)
                    metadata = {key: value for key, value in data.items() if key not in {"key", "sourcePayload"}}
                    metadata_digest = _digest(metadata)
                    existing = db.execute("SELECT * FROM sources WHERE patient_id=? AND system_id=? AND source_patient_id=? AND record_id=? AND revision_id=?", (patient_id, *identity.token(), source.revisionId)).fetchone()
                    alias = db.execute("SELECT source_id FROM aliases WHERE patient_id=? AND source_key=?", (patient_id, source.key)).fetchone()
                    if issue is None and existing:
                        if existing["payload_digest"] != payload_digest:
                            issue = {"code": "revision_payload_conflict", "source_key": source.key, "revision_id": source.revisionId, "message": "An immutable source revision was received with different clinical payload."}
                        elif existing["metadata_digest"] != metadata_digest:
                            issue = {"code": "revision_metadata_conflict", "source_key": source.key, "revision_id": source.revisionId, "message": "An immutable source revision was received with different provenance or revision metadata."}
                        elif alias and alias[0] != existing["id"]:
                            issue = {"code": "source_key_conflict", "source_key": source.key, "message": "The source key already identifies a different revision."}
                        else:
                            db.execute("INSERT OR IGNORE INTO aliases VALUES(?,?,?)", (patient_id, source.key, existing["id"]))
                            duplicate.append(source.key)
                            continue
                    elif issue is None and alias:
                        issue = {"code": "source_key_conflict", "source_key": source.key, "message": "The source key already identifies a different revision."}
                    if issue is None:
                        lineage = list(db.execute("SELECT revision_id,predecessor_id FROM sources WHERE patient_id=? AND system_id=? AND source_patient_id=? AND record_id=?", (patient_id, *identity.token())))
                        if self._lineage_cycle(lineage, source.revisionId, source.predecessorRevisionId):
                            issue = {"code": "invalid_revision_lineage", "source_key": source.key, "message": "The predecessor relationship would create a revision cycle."}
                    if issue:
                        rejected.append(source.key)
                        self._remember_issue(db, patient_id, issue)
                        continue
                    cursor = db.execute("INSERT INTO sources(patient_id,system_id,source_patient_id,record_id,revision_id,predecessor_id,source_key,operation,envelope_json,payload_digest,metadata_digest,received_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (patient_id, *identity.token(), source.revisionId, source.predecessorRevisionId, source.key, source.operation, _json(data), payload_digest, metadata_digest, received_at))
                    db.execute("INSERT INTO aliases VALUES(?,?,?)", (patient_id, source.key, cursor.lastrowid))
                    accepted.append(source.key)
                if history_completeness == "latest_only" or mode == "historical_import":
                    db.execute("UPDATE patients SET history_completeness=? WHERE patient_id=?", (history_completeness, patient_id))
            issues = self._issues(db, patient_id)
            changed = bool(accepted) or issues != before_issues
            if changed and not preserve_view:
                # Withdraw the old view inside the very same source transaction.
                db.execute("UPDATE patients SET revision=revision+1,view_json=NULL,view_revision=NULL,updated_at=? WHERE patient_id=?", (_now(), patient_id))
            elif changed:
                # A review-mode delivery keeps the last confirmed patient view
                # visible while the new source revision is being reviewed.
                db.execute("UPDATE patients SET revision=revision+1,updated_at=? WHERE patient_id=?", (_now(), patient_id))
                db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE patient_id=? AND status='pending'", (_now(), patient_id))
            revision = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()[0]
            result = {"accepted_keys": accepted, "duplicate_keys": duplicate, "rejected_keys": rejected, "issues": issues, "revision": revision, "no_op": not changed}
            if not previous:
                db.execute("INSERT INTO deliveries VALUES(?,?,?,?,?,?)", (patient_id, delivery_id, body_digest, body_json, _json(result), received_at))
            accepted_keys = set(accepted + duplicate)
            targets, rejected_targets = [], []
            for source in envelopes:
                canonical = db.execute("SELECT s.envelope_json FROM aliases a JOIN sources s ON s.id=a.source_id WHERE a.patient_id=? AND a.source_key=?", (patient_id, source.key)).fetchone() if source.key in accepted_keys else None
                target = self._source_ref(json.loads(canonical[0])) if canonical else self._source_ref(source.model_dump(mode="json"))
                collection = targets if canonical else rejected_targets
                if target not in collection:
                    collection.append(target)
            processing = {**{key: value for key, value in context.items() if key not in {
                "status", "source_revision", "baseline_publication", "started_at", "completed_at", "read_results",
                "target_refs", "rejected_target_refs", "delivery_attempt_id", "proposal_id", "patient_id", "delivery_id"}},
                "patient_id": patient_id, "delivery_id": delivery_id,
                "attempt_id": attempt_id, "source_revision": revision,
                "baseline_publication": baseline, "started_at": started_at, "completed_at": None,
                "status": "processing", "target_refs": targets, "rejected_target_refs": rejected_targets,
                "read_results": [], "proposal_id": None}
            result["processing"] = processing
            cursor = db.execute("INSERT INTO delivery_attempts(patient_id,delivery_id,received_at,request_json,result_json) VALUES(?,?,?,?,?)", (patient_id, delivery_id, received_at, body_json, _json(result)))
            result["delivery_attempt_id"] = cursor.lastrowid
            processing["delivery_attempt_id"] = cursor.lastrowid
            db.execute("UPDATE delivery_attempts SET result_json=? WHERE id=?", (_json(result), cursor.lastrowid))
            return result

    def current_sources(self, patient_id: str, include_inactive: bool = False) -> list[SourceEnvelope]:
        with self._read() as db:
            heads, _ = self._heads(self._rows(db, patient_id))
            return [SourceEnvelope.model_validate_json(row["envelope_json"]) for row in heads if include_inactive or row["operation"] != "retract"]

    def source_history(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            rows = self._rows(db, patient_id)
            heads, _ = self._heads(rows)
            head_ids = {row["id"] for row in heads}
            return [dict(json.loads(row["envelope_json"]), received_at=row["received_at"], is_head=row["id"] in head_ids, active=row["id"] in head_ids and row["operation"] != "retract") for row in rows]

    def current_issues(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return self._issues(db, patient_id)

    def origin_groups(self, patient_id: str) -> list[dict]:
        """Return shared origin identities without treating forwarded copies as votes."""
        with self._read() as db:
            rows = self._rows(db, patient_id)
            heads, _ = self._heads(rows)
            by_id = {row["id"]: row for row in rows}
            aliases = {row["source_key"]: row["source_id"] for row in db.execute("SELECT source_key,source_id FROM aliases WHERE patient_id=?", (patient_id,))}
            parent = {row["id"]: row["id"] for row in rows}

            def find(value):
                while parent[value] != value:
                    parent[value] = parent[parent[value]]
                    value = parent[value]
                return value

            for row in rows:
                previous = next((candidate for candidate in rows if candidate["system_id"] == row["system_id"] and candidate["source_patient_id"] == row["source_patient_id"] and candidate["record_id"] == row["record_id"] and candidate["revision_id"] == row["predecessor_id"]), None)
                if previous:
                    parent[find(row["id"])] = find(previous["id"])
                for link in json.loads(row["envelope_json"])["links"]:
                    target = aliases.get(link.get("recordKey"))
                    if link.get("relation") == "forwarded-from" and target:
                        parent[find(row["id"])] = find(target)
            groups = defaultdict(list)
            for row in heads:
                if row["operation"] != "retract":
                    groups[find(row["id"])].append(row["source_key"])
            return [{"origin_key": by_id[origin]["source_key"], "source_keys": sorted(keys)} for origin, keys in sorted(groups.items())]

    def revision(self, patient_id: str) -> int:
        with self._read() as db:
            row = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            return row[0] if row else 0

    @staticmethod
    def _source_ref(source: dict) -> dict:
        identity = source["identity"]
        return {"source_key": source["key"],
                "source_identity": [identity["systemId"], identity["sourcePatientId"], identity["recordId"]],
                "source_revision": source["revisionId"]}

    @staticmethod
    def _published_ref_db(db, patient_id: str) -> dict | None:
        from .source_coverage import publication_ref
        row = db.execute("SELECT published_view_json,published_revision,published_proposal_id FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        if not row or not row["published_view_json"]:
            return None
        return publication_ref(json.loads(row["published_view_json"]),
            publication_id=row["published_proposal_id"], source_revision=row["published_revision"])

    def published_reference(self, patient_id: str) -> dict | None:
        with self._read() as db:
            return self._published_ref_db(db, patient_id)

    @staticmethod
    def _processing_attempt_db(db, patient_id: str, attempt_id: str) -> dict | None:
        row = db.execute("SELECT id,result_json FROM delivery_attempts WHERE patient_id=? AND json_extract(result_json,'$.processing.attempt_id')=? ORDER BY id DESC LIMIT 1", (patient_id, attempt_id)).fetchone()
        if not row:
            return None
        return json.loads(row["result_json"]).get("processing")

    def processing_attempt(self, patient_id: str, attempt_id: str) -> dict | None:
        with self._read() as db:
            return self._processing_attempt_db(db, patient_id, attempt_id)

    def latest_processing_attempt(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT result_json FROM delivery_attempts WHERE patient_id=? AND json_type(result_json,'$.processing')='object' ORDER BY id DESC LIMIT 1", (patient_id,)).fetchone()
            return json.loads(row[0])["processing"] if row else None

    @classmethod
    def _source_history_db(cls, db, patient_id: str) -> list[dict]:
        rows = cls._rows(db, patient_id)
        heads, _ = cls._heads(rows)
        head_ids = {row["id"] for row in heads}
        return [dict(json.loads(row["envelope_json"]), received_at=row["received_at"],
            is_head=row["id"] in head_ids, active=row["id"] in head_ids and row["operation"] != "retract") for row in rows]

    @staticmethod
    def _published_history_db(db, patient_id: str) -> list[dict]:
        return [{"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
            "view": json.loads(row["view_json"]), "published_at": row["published_at"]}
            for row in db.execute("SELECT * FROM published_view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,))]

    def record_processing_source_result(self, patient_id: str, delivery_attempt_id: int,
                                        attempt_id: str, source_result: dict) -> bool:
        """记录本次读取的准确来源版本；迟到结果不能覆盖重试结果。"""
        with self._transaction() as db:
            row = db.execute("SELECT result_json FROM delivery_attempts WHERE id=? AND patient_id=?", (delivery_attempt_id, patient_id)).fetchone()
            result = json.loads(row[0]) if row else {}
            processing = result.get("processing") or {}
            if processing.get("attempt_id") != attempt_id or processing.get("status") != "processing":
                return False
            ref = source_result.get("source_ref")
            known = { _json(self._source_ref(source)) for source in self._source_history_db(db, patient_id) }
            if not ref or _json(ref) not in known:
                raise ValueError("A read result must identify an accepted source revision exactly.")
            normalized = dict(source_result)
            if normalized.get("attempt_id", attempt_id) != attempt_id:
                raise ValueError("The source result belongs to a different processing attempt.")
            outcome = normalized.get("primary_outcome") or normalized.get("outcome")
            if outcome not in {"facts", "no_relevant_facts", "failed", "control", "not_attempted"}:
                raise ValueError("Unknown source read outcome.")
            if outcome == "facts" and not normalized.get("fact_ids"):
                raise ValueError("A successful fact reading requires its exact fact identities.")
            if outcome == "no_relevant_facts" and (normalized.get("fact_ids") or not normalized.get("no_relevant_facts")):
                raise ValueError("A successful reading with no patient facts requires its explicit declaration.")
            if outcome == "control":
                source = next(value for value in self._source_history_db(db, patient_id) if self._source_ref(value) == ref)
                if source.get("operation") != "retract" or normalized.get("fact_ids"):
                    raise ValueError("A source control must identify an accepted retraction.")
            normalized["primary_outcome"] = outcome
            normalized["outcome"] = outcome
            previous = next((value for value in processing["read_results"] if value.get("source_ref") == ref), None)
            if previous:
                if previous != normalized:
                    raise ValueError("A source result is immutable within one processing attempt.")
                return True
            processing["read_results"].append(normalized)
            db.execute("UPDATE delivery_attempts SET result_json=? WHERE id=?", (_json(result), delivery_attempt_id))
            return True

    def _assert_candidate_db(self, db, patient_id: str, view: dict, processing: dict) -> None:
        from .source_coverage import assert_reviewable_coverage
        patient = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        published = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        assert_reviewable_coverage(view,
            current_publication_ref=self._published_ref_db(db, patient_id),
            current_source_revision=patient["revision"], saved_processing=processing,
            source_rows=self._source_history_db(db, patient_id),
            baseline_view=json.loads(published[0]) if published and published[0] else None)

    def commit_processing_attempt(self, patient_id: str, delivery_attempt_id: int, attempt_id: str,
                                  *, expected_source_revision: int, expected_publication_token: dict | None,
                                  proposed_view: dict | None = None, processing_result: dict,
                                  demo_receipt: dict | None = None, review: bool = True) -> dict:
        """读取结果、待审内容和演示游标一起提交，不留下半成功状态。"""
        with self._transaction() as db:
            row = db.execute("SELECT * FROM delivery_attempts WHERE id=? AND patient_id=?", (delivery_attempt_id, patient_id)).fetchone()
            result = json.loads(row["result_json"]) if row else {}
            processing = result.get("processing") or {}
            if processing.get("attempt_id") != attempt_id or processing.get("status") != "processing":
                raise ValueError("This processing attempt is no longer active.")
            patient = db.execute("SELECT * FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            if (not patient or patient["revision"] != expected_source_revision
                    or processing.get("source_revision") != expected_source_revision
                    or self._published_ref_db(db, patient_id) != expected_publication_token
                    or processing.get("baseline_publication") != expected_publication_token):
                raise ValueError("The sources or confirmed pathway changed while this update was being prepared.")
            run = None
            if processing.get("run_id"):
                run = db.execute("SELECT * FROM demo_runs WHERE patient_id=?", (patient_id,)).fetchone()
                if (not run or run["run_id"] != processing["run_id"]
                        or run["inflight_delivery_index"] != processing.get("step_index")
                        or run["inflight_attempt_id"] != attempt_id):
                    raise ValueError("This result belongs to an earlier demo attempt.")
            immutable = {"patient_id", "delivery_id", "attempt_id", "run_id", "step_index", "delivery_attempt_id", "source_revision",
                         "baseline_publication", "started_at", "target_refs", "rejected_target_refs", "proposal_id"}
            for key in immutable & processing_result.keys():
                if processing_result[key] != processing.get(key):
                    raise ValueError("Processing identity and source baseline cannot be changed at commit.")
            recorded = processing.get("read_results", [])
            if processing_result.get("read_results", recorded) != recorded:
                raise ValueError("Only durable source read results can be committed.")
            status = processing_result.get("status")
            if status not in {"reviewable", "no_patient_change", "failed", "discarded"}:
                raise ValueError("Unknown processing completion status.")
            outcomes = {_json(value["source_ref"]): value.get("primary_outcome") or value.get("outcome")
                        for value in recorded}
            target_refs = processing.get("target_refs", [])
            failed_targets = [ref for ref in target_refs
                if outcomes.get(_json(ref)) not in {"facts", "no_relevant_facts", "control"}]
            for ref in processing.get("rejected_target_refs", []):
                if ref not in failed_targets:
                    failed_targets.append(ref)
            if ("targets_complete" in processing_result
                    and processing_result["targets_complete"] != (not failed_targets)):
                raise ValueError("The completed target status differs from the durable source readings.")
            if ("failed_target_refs" in processing_result
                    and {_json(ref) for ref in processing_result["failed_target_refs"]} != {_json(ref) for ref in failed_targets}):
                raise ValueError("The failed target list differs from the durable source readings.")
            if status in {"reviewable", "no_patient_change"} and not any(
                    outcomes.get(_json(ref)) in {"facts", "no_relevant_facts", "control"} for ref in target_refs):
                raise ValueError("A failed or rejected update cannot be presented as a successful reading.")
            completed = {**processing, **{key: value for key, value in processing_result.items() if key not in immutable},
                         "read_results": recorded, "completed_at": _now(),
                         "targets_complete": not failed_targets, "failed_target_refs": failed_targets}
            if proposed_view is not None:
                if status != "reviewable":
                    raise ValueError("Only a reviewable reading can create a pathway proposal.")
                self._assert_candidate_db(db, patient_id, proposed_view, completed)
                proposal_id = self._save_proposal_db(db, patient_id, expected_source_revision, proposed_view)
                completed["proposal_id"] = proposal_id
                if not review:
                    saved_view = json.loads(db.execute("SELECT view_json FROM pathway_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()[0])
                    self._publish_db(db, patient_id, proposal_id, expected_source_revision, saved_view, completed["completed_at"])
                    db.execute("UPDATE pathway_proposals SET status='approved',decided_at=? WHERE proposal_id=?", (completed["completed_at"], proposal_id))
            elif status == "reviewable":
                raise ValueError("A reviewable result requires its candidate pathway.")
            result["processing"] = completed
            result["proposal_id"] = completed.get("proposal_id")
            if demo_receipt is not None:
                if demo_receipt.get("delivery_id") != row["delivery_id"]:
                    raise ValueError("The demo receipt belongs to a different delivery.")
                receipt = {**demo_receipt, "attempt_id": attempt_id, "proposal_id": completed.get("proposal_id"),
                           "processing": completed}
                if (status in {"failed", "discarded"} or failed_targets) and not receipt.get("error"):
                    receipt["error"] = "Some records could not be read. Retry this update before continuing."
                result["demo_receipt"] = receipt
            else:
                receipt = None
            db.execute("UPDATE delivery_attempts SET result_json=? WHERE id=?", (_json(result), delivery_attempt_id))
            if run:
                if receipt is None:
                    raise ValueError("A demo processing commit requires its step receipt.")
                index = processing["step_index"]
                db.execute("INSERT INTO demo_step_receipts(patient_id,run_id,step_index,receipt_json,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(patient_id,run_id,step_index) DO UPDATE SET receipt_json=excluded.receipt_json,updated_at=excluded.updated_at", (patient_id, run["run_id"], index, _json(receipt), completed["completed_at"]))
                error = receipt.get("error")
                db.execute("UPDATE demo_runs SET next_delivery_index=MAX(next_delivery_index,?),inflight_delivery_index=?,inflight_attempt_id=?,phase=?,error=?,updated_at=? WHERE patient_id=? AND run_id=? AND inflight_attempt_id=?", (index if error else index + 1, index if error else None, attempt_id if error else None, "failed" if error else "idle", error, completed["completed_at"], patient_id, run["run_id"], attempt_id))
            proposal = None
            if completed.get("proposal_id"):
                saved = db.execute("SELECT * FROM pathway_proposals WHERE proposal_id=?", (completed["proposal_id"],)).fetchone()
                proposal = dict(saved, view=json.loads(saved["view_json"]))
            pathway = proposal["view"] if proposal and proposal["status"] == "pending" else None
            if proposal and proposal["status"] == "approved":
                published_row = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
                pathway = json.loads(published_row[0]) if published_row and published_row[0] else None
            return {"proposal": proposal, "proposal_id": completed.get("proposal_id"), "processing": completed,
                    "receipt": result, "demo_receipt": receipt, "pathway": pathway}

    def save_view(self, patient_id: str, base_revision: int, view: dict) -> bool:
        publishable = dict(view)
        publishable.pop("patient_content_candidate", None)
        encoded = _json(publishable)
        with self._transaction() as db:
            cursor = db.execute("UPDATE patients SET view_json=?,view_revision=?,published_view_json=?,published_revision=?,published_proposal_id=NULL WHERE patient_id=? AND revision=?", (encoded, base_revision, encoded, base_revision, patient_id, base_revision))
            accepted = cursor.rowcount == 1
            if accepted:
                db.execute("INSERT INTO view_snapshots(patient_id,revision,view_json,saved_at) VALUES(?,?,?,?)", (patient_id, base_revision, encoded, _now()))
                db.execute("UPDATE pathway_proposals SET view_json=? WHERE patient_id=? AND source_revision=? AND status='pending'",
                           (_json(view), patient_id, base_revision))
            return accepted

    def latest_view(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT view_json FROM patients WHERE patient_id=? AND view_revision=revision", (patient_id,)).fetchone()
            return json.loads(row[0]) if row and row[0] else None

    def save_proposal(self, patient_id: str, source_revision: int, view: dict) -> str:
        """Save one candidate pathway while retaining the last published view."""
        with self._transaction() as db:
            if view.get("wording_review"):
                self._assert_proposal_publication_db(db, patient_id, view)
            elif (view.get("source_state") or {}).get("manifest"):
                manifest = view["source_state"]["manifest"]
                processing = self._processing_attempt_db(db, patient_id, manifest.get("attempt_id"))
                if not processing:
                    raise ValueError("This update has no completed reading attempt.")
                self._assert_candidate_db(db, patient_id, view, processing)
            return self._save_proposal_db(db, patient_id, source_revision, view)

    @staticmethod
    def _clinical_facts(view: dict) -> list[dict]:
        from .wording_review import DISPLAY_FIELDS
        values = {}
        for track in view.get("tracks", []):
            for activity in track.get("activities", []):
                for fact in activity.get("facts", []):
                    clinical = {key: value for key, value in fact.items() if key not in DISPLAY_FIELDS}
                    token = fact.get("fact_id") or _digest(clinical)
                    if token in values and values[token] != clinical:
                        raise ValueError("Two clinical facts share an identity but differ.")
                    values[token] = clinical
        return [values[key] for key in sorted(values)]

    def _save_proposal_db(self, db, patient_id: str, source_revision: int, view: dict) -> str:
        patient = db.execute("SELECT revision,view_revision,published_revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        if not patient or patient["revision"] != source_revision:
            raise ValueError("The source revision changed before the proposal was saved.")
        value = json.loads(_json(view))
        state = value.setdefault("source_state", {})
        base = self._published_ref_db(db, patient_id)
        if "publication_base" in state and state["publication_base"] != base:
            raise ValueError("The confirmed pathway changed before the proposal was saved.")
        state["publication_base"] = base
        proposal_id = str(uuid.uuid4())
        db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE patient_id=? AND status='pending'", (_now(), patient_id))
        db.execute("INSERT INTO pathway_proposals(proposal_id,patient_id,source_revision,base_published_revision,view_json,status,created_at) VALUES(?,?,?,?,?,'pending',?)",
            (proposal_id, patient_id, source_revision, patient["published_revision"] if patient["published_revision"] is not None else patient["view_revision"], _json(value), _now()))
        return proposal_id

    @staticmethod
    def _publish_db(db, patient_id: str, proposal_id: str, source_revision: int, view: dict, published_at: str) -> None:
        # Move the reviewed event-level wording into the same immutable
        # publication snapshot as the legacy view. The candidate remains in
        # the proposal audit row, while the patient receives only approved
        # content bound to this proposal's baseline and source manifest.
        from .patient_content_integration import approve_patient_content_candidate
        from .source_coverage import manifest_digest

        previous_row = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        previous_view = json.loads(previous_row[0]) if previous_row and previous_row[0] else None
        publishable = json.loads(_json(view))
        candidate = publishable.pop("patient_content_candidate", None)
        state = publishable.get("source_state") or {}
        manifest = state.get("manifest")
        content = approve_patient_content_candidate(
            candidate,
            publication_base=state.get("publication_base"),
            source_manifest_digest=manifest_digest(manifest) if isinstance(manifest, dict) else None,
        )
        if content is not None:
            publishable["patient_content"] = content
        encoded = _json(publishable)
        db.execute("UPDATE patients SET view_json=?,view_revision=?,published_view_json=?,published_revision=?,published_proposal_id=?,updated_at=? WHERE patient_id=?",
            (encoded, source_revision, encoded, source_revision, proposal_id, published_at, patient_id))
        db.execute("INSERT INTO view_snapshots(patient_id,revision,view_json,saved_at) VALUES(?,?,?,?)", (patient_id, source_revision, encoded, published_at))
        db.execute("INSERT INTO published_view_snapshots(patient_id,source_revision,proposal_id,view_json,published_at) VALUES(?,?,?,?,?)", (patient_id, source_revision, proposal_id, encoded, published_at))
        Store._publish_notifications_db(db, patient_id, proposal_id, source_revision, previous_view, publishable, published_at)

    @staticmethod
    def _notification_dict(row, read_at=None) -> dict:
        item = dict(row)
        item.pop("source_refs_json", None)
        item.pop("content_digest", None)
        item.pop("created_at", None)
        item["source_refs"] = json.loads(row["source_refs_json"])
        item["read_at"] = read_at
        return item

    @staticmethod
    def _publish_notifications_db(db, patient_id: str, publication_id: str, publication_version,
                                  previous_view: dict | None, current_view: dict, available_at: str) -> int:
        """Persist source-backed notifications after the publication snapshot is ready.

        The read state is deliberately kept in patient_notification_reads, so a
        publication can remain immutable while the patient marks an item read.
        """
        source_rows = Store._source_history_db(db, patient_id)
        source_operations = {row.get("key"): row.get("operation") for row in source_rows}
        candidates = _notification_candidates(previous_view, current_view, source_operations)
        inserted = 0
        for candidate in candidates:
            notification_id = "notification-" + hashlib.sha256(
                _json([patient_id, candidate["event_id"], candidate["content_digest"]]).encode("utf-8")
            ).hexdigest()[:32]
            previous = db.execute(
                "SELECT notification_id FROM patient_notifications WHERE patient_id=? AND event_id=? "
                "AND notification_id<>? ORDER BY available_at DESC, notification_id DESC LIMIT 1",
                (patient_id, candidate["event_id"], notification_id),
            ).fetchone()
            supersedes_id = previous[0] if previous else None
            cursor = db.execute(
                """INSERT OR IGNORE INTO patient_notifications(
                    notification_id,patient_id,kind,priority,title,body,action_label,
                    publication_id,publication_version,event_id,target_route,target_identity,
                    occurred_at,available_at,source_refs_json,supersedes_id,audience,content_digest,created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (notification_id, patient_id, candidate["kind"], candidate["priority"],
                 candidate["title"], candidate["body"], candidate["action_label"],
                 publication_id, publication_version, candidate["event_id"], candidate["target_route"],
                 candidate["target_identity"], candidate["occurred_at"], available_at,
                 _json(candidate["source_refs"]), supersedes_id, "patient", candidate["content_digest"], available_at),
            )
            inserted += cursor.rowcount
        return inserted

    def update_proposal_view(self, patient_id: str, proposal_id: str, view: dict) -> bool:
        with self._transaction() as db:
            proposal = db.execute("SELECT source_revision,view_json FROM pathway_proposals WHERE patient_id=? AND proposal_id=? AND status='pending'",
                                  (patient_id, proposal_id)).fetchone()
            if not proposal:
                return False
            previous_view = json.loads(proposal["view_json"])
            previous_state = json.loads(proposal["view_json"]).get("source_state", {})
            state = view.get("source_state", {})
            for key in ("publication_base", "manifest"):
                if state.get(key) != previous_state.get(key):
                    raise ValueError("A proposal edit cannot change its publication or source coverage evidence.")
            if self._clinical_facts(view) != self._clinical_facts(previous_view):
                raise ValueError("A proposal edit cannot change its source clinical facts.")
            if view.get("patient_content_candidate") != previous_view.get("patient_content_candidate"):
                raise ValueError("A proposal context update cannot change the event-level patient draft.")
            encoded = _json(view)
            cursor = db.execute("UPDATE pathway_proposals SET view_json=? WHERE patient_id=? AND proposal_id=? AND status='pending'",
                               (encoded, patient_id, proposal_id))
            return cursor.rowcount == 1

    def _edit_activity_field(self, patient_id: str, proposal_id: str, activity_id: str, field: str,
                             new_value: str, note: str = "", editor: str = "demo_clinician") -> dict:
        if field not in {"title", "patient_explanation"}:
            raise ValueError("Only the patient-facing title or explanation can be edited.")
        new_value = (new_value or "").strip()
        if not new_value or len(new_value) > 500:
            raise ValueError("An edited patient-facing value is required.")
        with self._transaction() as db:
            patient = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            proposal = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND proposal_id=?", (patient_id, proposal_id)).fetchone()
            if not proposal or proposal["status"] != "pending":
                raise ValueError("This pathway proposal is no longer pending.")
            if not patient or proposal["source_revision"] != patient["revision"]:
                raise ValueError("This pathway proposal is out of date.")
            view = json.loads(proposal["view_json"])
            target = next((activity for track in view.get("tracks", []) for activity in track.get("activities", []) if activity.get("id") == activity_id), None)
            if not target:
                raise ValueError("The activity was not found in this pathway proposal.")
            old_value = target.get(field, "")
            source_quote = next((quote for fact in target.get("facts", []) for quote in fact.get("evidence_quotes", [])), None)
            if not target.get("source_keys") or not source_quote:
                raise ValueError("An activity without a source record cannot be edited.")
            target[field] = new_value
            target.setdefault("patient_wording_overrides", {})[field] = new_value
            # 人工改写马上进入同一待审提案的患者预览，原始事实保持。
            from .presentation import add_care_steps
            add_care_steps(view)
            db.execute("UPDATE pathway_proposals SET view_json=? WHERE proposal_id=?", (_json(view), proposal_id))
            edited_at = _now()
            db.execute("INSERT INTO proposal_edits(proposal_id,patient_id,activity_id,field,old_title,new_title,source_quote,note,editor,edited_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (proposal_id, patient_id, activity_id, field, old_value, new_value, source_quote, note, editor, edited_at))
            return {"proposal_id": proposal_id, "activity_id": activity_id, "field": field,
                    "old_value": old_value, "new_value": new_value, "note": note,
                    "source_quote": source_quote, "editor": editor, "edited_at": edited_at, "view": view}

    def edit_activity_field(self, patient_id: str, proposal_id: str, activity_id: str, field: str,
                            value: str, note: str = "", editor: str = "demo_clinician") -> dict:
        return self._edit_activity_field(patient_id, proposal_id, activity_id, field, value, note, editor)

    def edit_activity_wording(self, patient_id: str, proposal_id: str, activity_id: str,
                              title: str, patient_explanation: str, expected_title: str,
                              expected_patient_explanation: str, note: str,
                              editor: str = "demo_clinician") -> dict:
        """标题与说明同次保存；校验、冲突检查和审计记录处于同一事务。"""
        values = {"title": title.strip(), "patient_explanation": patient_explanation.strip()}
        if not values["title"] or any(len(value) > 500 for value in values.values()):
            raise ValueError("A title is required and each wording field must be 500 characters or fewer.")
        if not note.strip() or len(note) > 500:
            raise ValueError("Add a reason for the wording change using 500 characters or fewer.")
        with self._transaction() as db:
            patient = db.execute("SELECT revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            proposal = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND proposal_id=?", (patient_id, proposal_id)).fetchone()
            if not proposal or proposal["status"] != "pending":
                raise ValueError("This pathway proposal is no longer pending.")
            if not patient or proposal["source_revision"] != patient["revision"]:
                raise ValueError("This pathway proposal is out of date.")
            view = json.loads(proposal["view_json"])
            original_facts = self._clinical_facts(view)
            target = next((activity for track in view.get("tracks", []) for activity in track.get("activities", []) if activity.get("id") == activity_id), None)
            if not target:
                raise ValueError("The activity was not found in this pathway proposal.")
            if (target.get("title", "") != expected_title
                    or target.get("patient_explanation", target.get("patientExplanation", "")) != expected_patient_explanation):
                raise ValueError("The saved wording has changed since you opened this draft. Refresh the review before saving.")
            source_quote = next((quote for fact in target.get("facts", []) for quote in fact.get("evidence_quotes", [])), None)
            if not target.get("source_keys") or not source_quote:
                raise ValueError("An activity without a source record cannot be edited.")
            changes = [(field, target.get(field, ""), value) for field, value in values.items() if target.get(field, "") != value]
            for field, _, value in changes:
                target[field] = value
                target.setdefault("patient_wording_overrides", {})[field] = value
            from .presentation import add_care_steps
            add_care_steps(view)
            if self._clinical_facts(view) != original_facts:
                raise ValueError("A wording edit cannot change the source clinical facts.")
            edited_at = _now()
            db.execute("UPDATE pathway_proposals SET view_json=? WHERE patient_id=? AND proposal_id=? AND status='pending'", (_json(view), patient_id, proposal_id))
            for field, old_value, new_value in changes:
                db.execute("INSERT INTO proposal_edits(proposal_id,patient_id,activity_id,field,old_title,new_title,source_quote,note,editor,edited_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (proposal_id, patient_id, activity_id, field, old_value, new_value, source_quote, note.strip(), editor, edited_at))
            return {"proposal_id": proposal_id, "activity_id": activity_id, "fields": list(values),
                    "note": note.strip(), "editor": editor, "edited_at": edited_at, "view": view}

    def published_view(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            return json.loads(row[0]) if row and row[0] else None

    def published_snapshot(self, patient_id: str) -> dict:
        """同一数据库快照内取得患者内容和准确发布标识。"""
        from .source_coverage import publication_ref
        with self._read() as db:
            row = db.execute("""SELECT published_view_json,published_revision,published_proposal_id
                FROM patients WHERE patient_id=?""", (patient_id,)).fetchone()
            view = json.loads(row["published_view_json"]) if row and row["published_view_json"] else None
            return {"view": view,
                    "publication_ref": publication_ref(view, publication_id=row["published_proposal_id"],
                        source_revision=row["published_revision"]) if view is not None else None}

    def publication_state(self, patient_id: str) -> dict:
        """Poll publication metadata without decoding any medical view or proposal."""
        with self._read() as db:
            row = db.execute("""SELECT published_revision,published_proposal_id,
                    CASE WHEN published_view_json IS NOT NULL THEN 1 ELSE 0 END AS has_published_view,
                    (SELECT CASE WHEN json_extract(proposal.view_json,'$.wording_review.id') IS NOT NULL
                        THEN 'wording' ELSE 'clinical' END FROM pathway_proposals proposal
                        WHERE proposal.patient_id=patients.patient_id AND proposal.status='pending'
                        ORDER BY proposal.created_at DESC LIMIT 1) AS review_kind,
                    EXISTS(SELECT 1 FROM pathway_proposals proposal
                        WHERE proposal.patient_id=patients.patient_id AND proposal.status='pending') AS review_pending
                FROM patients WHERE patient_id=?""", (patient_id,)).fetchone()
            return {"version": row["published_revision"] if row else None,
                    "publication_id": row["published_proposal_id"] if row else None,
                    "review_kind": row["review_kind"] if row else None,
                    "has_published_view": bool(row and row["has_published_view"]),
                    "review_pending": bool(row and row["review_pending"])}

    def list_notifications(self, patient_id: str, *, unread_only: bool = False,
                           limit: int | None = None) -> list[dict]:
        """Read the durable notification projection and its separate read state."""
        query = """SELECT notification.*, read_state.read_at
                   FROM patient_notifications notification
                   LEFT JOIN patient_notification_reads read_state
                     ON read_state.patient_id=notification.patient_id
                    AND read_state.notification_id=notification.notification_id
                   WHERE notification.patient_id=?"""
        values: list[object] = [patient_id]
        if unread_only:
            query += " AND read_state.read_at IS NULL"
        # Unread items are first so the endpoint can be used for the home badge.
        query += " ORDER BY CASE WHEN read_state.read_at IS NULL THEN 0 ELSE 1 END, notification.available_at DESC, notification.notification_id DESC"
        if limit is not None:
            if limit < 0:
                raise ValueError("Notification limit must not be negative.")
            query += " LIMIT ?"
            values.append(limit)
        with self._read() as db:
            return [self._notification_dict(row, row["read_at"])
                    for row in db.execute(query, values)]

    def unread_notification_count(self, patient_id: str) -> int:
        with self._read() as db:
            return int(db.execute(
                """SELECT COUNT(*) FROM patient_notifications notification
                   LEFT JOIN patient_notification_reads read_state
                     ON read_state.patient_id=notification.patient_id
                    AND read_state.notification_id=notification.notification_id
                   WHERE notification.patient_id=? AND read_state.read_at IS NULL""",
                (patient_id,),
            ).fetchone()[0])

    # Short aliases keep the store API discoverable for callers that use the
    # product wording rather than the database terminology.
    notification_count = unread_notification_count

    def mark_notification_read(self, patient_id: str, notification_id: str,
                               read_at: str | None = None) -> dict:
        read_at = read_at or _now()
        _timestamp(read_at)
        with self._transaction() as db:
            notification = db.execute(
                "SELECT * FROM patient_notifications WHERE patient_id=? AND notification_id=?",
                (patient_id, notification_id),
            ).fetchone()
            if not notification:
                raise ValueError("Notification not found for this patient.")
            db.execute(
                "INSERT INTO patient_notification_reads(patient_id,notification_id,read_at) VALUES(?,?,?) "
                "ON CONFLICT(patient_id,notification_id) DO UPDATE SET read_at=excluded.read_at",
                (patient_id, notification_id, read_at),
            )
            row = db.execute("SELECT * FROM patient_notifications WHERE patient_id=? AND notification_id=?",
                             (patient_id, notification_id)).fetchone()
            return self._notification_dict(row, read_at)

    def mark_all_notifications_read(self, patient_id: str, read_at: str | None = None) -> int:
        read_at = read_at or _now()
        _timestamp(read_at)
        with self._transaction() as db:
            cursor = db.execute(
                """INSERT INTO patient_notification_reads(patient_id,notification_id,read_at)
                   SELECT notification.patient_id,notification.notification_id,?
                   FROM patient_notifications notification
                   LEFT JOIN patient_notification_reads read_state
                     ON read_state.patient_id=notification.patient_id
                    AND read_state.notification_id=notification.notification_id
                   WHERE notification.patient_id=? AND read_state.read_at IS NULL
                   ON CONFLICT(patient_id,notification_id) DO UPDATE SET read_at=excluded.read_at""",
                (read_at, patient_id),
            )
            return cursor.rowcount

    def notifications(self, patient_id: str, *, unread_only: bool = False,
                      limit: int | None = None) -> list[dict]:
        return self.list_notifications(patient_id, unread_only=unread_only, limit=limit)

    def pending_proposal(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1", (patient_id,)).fetchone()
            return dict(row, view=json.loads(row["view_json"])) if row else None

    def review_preview_snapshot(self, patient_id: str, proposal_id: str) -> dict:
        """同一读取快照绑定患者、待审提案、来源版本与已保存编辑次数。"""
        with self._read() as db:
            row = db.execute("""SELECT proposal.*,patient.revision AS current_source_revision,
                (SELECT COUNT(*) FROM proposal_edits edit WHERE edit.patient_id=proposal.patient_id
                  AND edit.proposal_id=proposal.proposal_id) AS edit_count
                FROM pathway_proposals proposal JOIN patients patient ON patient.patient_id=proposal.patient_id
                WHERE proposal.patient_id=? AND proposal.proposal_id=?""", (patient_id, proposal_id)).fetchone()
            if not row or row["status"] != "pending":
                raise ValueError("This preview proposal is no longer pending. Refresh the review.")
            if row["source_revision"] != row["current_source_revision"]:
                raise ValueError("This preview proposal is out of date. Refresh the review.")
            return {"proposal_id": proposal_id, "patient_id": patient_id, "source_revision": row["source_revision"],
                    "edit_count": row["edit_count"], "view": json.loads(row["view_json"])}

    def proposal(self, proposal_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT * FROM pathway_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
            return dict(row, view=json.loads(row["view_json"])) if row else None

    def latest_proposal(self, patient_id: str) -> dict | None:
        """The newest proposal, including rejected updates, for demo recovery."""
        with self._read() as db:
            row = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1",
                             (patient_id,)).fetchone()
            return dict(row, view=json.loads(row["view_json"])) if row else None

    def demo_run(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT * FROM demo_runs WHERE patient_id=?", (patient_id,)).fetchone()
            return dict(row) if row else None

    def save_demo_run(self, run: dict, *, expected_run_id: str | None = None) -> bool:
        """Create/replace a run only if the caller still owns the previous run."""
        with self._transaction() as db:
            row = db.execute("SELECT run_id FROM demo_runs WHERE patient_id=?", (run["patient_id"],)).fetchone()
            if (row["run_id"] if row else None) != expected_run_id:
                return False
            db.execute("""INSERT INTO demo_runs(patient_id,run_id,case_id,mode,scenario_id,next_delivery_index,
                          inflight_delivery_index,phase,error,updated_at,queue_version,queue_fingerprint,inflight_attempt_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(patient_id) DO UPDATE SET run_id=excluded.run_id,case_id=excluded.case_id,
                          mode=excluded.mode,scenario_id=excluded.scenario_id,next_delivery_index=excluded.next_delivery_index,
                          inflight_delivery_index=excluded.inflight_delivery_index,phase=excluded.phase,
                          error=excluded.error,updated_at=excluded.updated_at,
                          queue_version=excluded.queue_version,queue_fingerprint=excluded.queue_fingerprint,
                          inflight_attempt_id=excluded.inflight_attempt_id""",
                       (run["patient_id"], run["run_id"], run["case_id"], run["mode"], run.get("scenario_id"),
                        run.get("next_delivery_index", 0), run.get("inflight_delivery_index"),
                        run.get("phase", "idle"), run.get("error"), _now(),
                        run.get("queue_version"), run.get("queue_fingerprint"), run.get("inflight_attempt_id")))
            return True

    def save_demo_step_receipt(self, patient_id: str, run_id: str, index: int, receipt: dict) -> bool:
        """独立保存接收结果；旧运行的迟到结果不能附到新运行上。"""
        with self._transaction() as db:
            current = db.execute("SELECT run_id,inflight_delivery_index,inflight_attempt_id FROM demo_runs WHERE patient_id=?",
                                 (patient_id,)).fetchone()
            if (not current or current["run_id"] != run_id or current["inflight_delivery_index"] != index
                    or current["inflight_attempt_id"] != receipt.get("attempt_id")):
                return False
            db.execute("""INSERT INTO demo_step_receipts(patient_id,run_id,step_index,receipt_json,updated_at)
                          VALUES(?,?,?,?,?) ON CONFLICT(patient_id,run_id,step_index)
                          DO UPDATE SET receipt_json=excluded.receipt_json,updated_at=excluded.updated_at""",
                       (patient_id, run_id, index, _json(receipt), _now()))
            return True

    def demo_step_receipt(self, patient_id: str, run_id: str, index: int | None = None) -> dict | None:
        with self._read() as db:
            query = "SELECT receipt_json FROM demo_step_receipts WHERE patient_id=? AND run_id=?"
            values = [patient_id, run_id]
            if index is not None:
                query += " AND step_index=?"
                values.append(index)
            row = db.execute(query + " ORDER BY step_index DESC LIMIT 1", values).fetchone()
            return json.loads(row[0]) if row else None

    def start_demo_step(self, patient_id: str, run_id: str, index: int, *, attempt_id: str | None = None,
                        expected_inflight_attempt_id: str | None = None) -> bool:
        with self._transaction() as db:
            cursor = db.execute("""UPDATE demo_runs SET inflight_delivery_index=?,inflight_attempt_id=?,
                                   phase=CASE WHEN phase='clearing' THEN 'clearing' ELSE 'processing' END,
                                   error=NULL,updated_at=?
                                   WHERE patient_id=? AND run_id=? AND inflight_attempt_id IS ?""",
                                (index, attempt_id or str(uuid.uuid4()), _now(), patient_id, run_id,
                                 expected_inflight_attempt_id))
            return cursor.rowcount == 1

    def mark_demo_cleared(self, patient_id: str, run_id: str, index: int,
                          *, attempt_id: str | None = None) -> bool:
        with self._transaction() as db:
            cursor = db.execute("""UPDATE demo_runs SET phase='processing',error=NULL,updated_at=?
                                   WHERE patient_id=? AND run_id=? AND inflight_delivery_index=?
                                   AND inflight_attempt_id IS ? AND phase='clearing'""",
                                (_now(), patient_id, run_id, index, attempt_id))
            return cursor.rowcount == 1

    def finish_demo_step(self, patient_id: str, run_id: str, index: int, *, error: str | None = None,
                         attempt_id: str | None = None) -> bool:
        with self._transaction() as db:
            cursor = db.execute("""UPDATE demo_runs SET next_delivery_index=MAX(next_delivery_index,?),
                                   inflight_delivery_index=?,inflight_attempt_id=?,phase=?,error=?,updated_at=?
                                   WHERE patient_id=? AND run_id=? AND inflight_delivery_index=? AND inflight_attempt_id IS ?""",
                                (index if error else index + 1, index if error else None, attempt_id if error else None,
                                 "failed" if error else "idle", error, _now(), patient_id, run_id, index, attempt_id))
            return cursor.rowcount == 1

    def fail_demo_step(self, patient_id: str, run_id: str, index: int, error: str,
                       *, attempt_id: str | None = None) -> bool:
        with self._transaction() as db:
            cursor = db.execute("""UPDATE demo_runs SET
                                   phase=CASE WHEN phase='clearing' THEN 'clearing' ELSE 'failed' END,
                                   error=?,updated_at=?
                                   WHERE patient_id=? AND run_id=? AND inflight_delivery_index=? AND inflight_attempt_id IS ?""",
                                (error, _now(), patient_id, run_id, index, attempt_id))
            return cursor.rowcount == 1

    def decide_proposal(self, patient_id: str, proposal_id: str, decision: str, note: str | None = None, reviewer: str | None = None, *, expected_edit_count: int | None = None) -> dict:
        if decision not in {"approved", "rejected"}:
            raise ValueError("Unknown proposal decision")
        error = None
        result = None
        with self._transaction() as db:
            patient = db.execute("SELECT * FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            proposal = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND proposal_id=?", (patient_id, proposal_id)).fetchone()
            if not proposal:
                error = "The pathway proposal was not found for this patient."
            elif proposal["status"] != "pending":
                error = "This pathway proposal has already been decided or replaced."
            elif expected_edit_count is not None and expected_edit_count != db.execute(
                    "SELECT COUNT(*) FROM proposal_edits WHERE patient_id=? AND proposal_id=?", (patient_id, proposal_id)).fetchone()[0]:
                error = "The saved wording has changed since this review and preview. Refresh before deciding; nothing was published."
            elif not patient or proposal["source_revision"] != patient["revision"]:
                db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE proposal_id=?", (_now(), proposal_id))
                error = "This proposal is out of date because newer source information has arrived."
            else:
                decided_at = _now()
                view = json.loads(proposal["view_json"]) if decision == "approved" else None
                if decision == "approved":
                    try:
                        self._assert_proposal_publication_db(db, patient_id, view)
                    except ValueError as failure:
                        db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE proposal_id=?", (decided_at, proposal_id))
                        error = str(failure)
                    else:
                        self._publish_db(db, patient_id, proposal_id, proposal["source_revision"], view, decided_at)
                if not error:
                    db.execute("UPDATE pathway_proposals SET status=?,decided_at=?,decision_note=?,reviewer=? WHERE proposal_id=?",
                               (decision, decided_at, note, reviewer, proposal_id))
                    result = {"proposal_id": proposal_id, "status": decision, "decided_at": decided_at, "reviewer": reviewer, "view": view}
        if error:
            raise ValueError(error)
        return result

    def _assert_proposal_publication_db(self, db, patient_id: str, view: dict) -> None:
        state = view.get("source_state") or {}
        if "publication_base" not in state or state["publication_base"] != self._published_ref_db(db, patient_id):
            raise ValueError("The confirmed care pathway changed or this older update cannot be verified. Regenerate it before publication.")
        manifest = state.get("manifest")
        if view.get("wording_review"):
            row = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            published = json.loads(row[0]) if row and row[0] else None
            if (not published or manifest != (published.get("source_state") or {}).get("manifest")
                    or self._clinical_facts(view) != self._clinical_facts(published) or view.get("as_of") != published.get("as_of")
                    or view.get("source_documents") != published.get("source_documents")):
                raise ValueError("A wording-only update cannot change clinical facts, sources or clinical time.")
            from .source_coverage import recover_published_coverage
            coverage = recover_published_coverage(published, self._source_history_db(db, patient_id))
            if not coverage.complete:
                raise ValueError("The published facts cannot be verified for this wording update.")
        elif manifest:
            processing = self._processing_attempt_db(db, patient_id, manifest.get("attempt_id"))
            if not processing:
                raise ValueError("This update has no completed reading attempt; regenerate it before publication.")
            self._assert_candidate_db(db, patient_id, view, processing)
        else:
            from .source_coverage import recover_published_coverage
            coverage = recover_published_coverage(view, self._source_history_db(db, patient_id))
            if not coverage.complete or not coverage.facts:
                raise ValueError("This older update has no verifiable clinical facts; regenerate it before publication.")

    def published_history(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return self._published_history_db(db, patient_id)

    def iter_published_history(self, patient_id: str):
        """按同一读取快照逐份核验旧发布，避免同时解析全部大型旧页面。"""
        with self._read() as db:
            for row in db.execute("SELECT * FROM published_view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,)):
                yield {"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
                       "view": json.loads(row["view_json"]), "published_at": row["published_at"]}

    def iter_published_evidence(self, patient_id: str, *, lazy: bool = False):
        """只为历史来源核验读取事实和元数据；完整审计页面仍由原接口提供。

        页面中重复的展示摘要及活动历史不参与来源核验，故不搬入Python。
        结构异常时保留完整原页交给同一核验器，绝不静默过滤坏事实。
        """
        query = """
            SELECT CASE WHEN json_type(view_json) = 'object'
                AND coalesce(json_type(view_json, '$.tracks'), 'array') = 'array'
                AND coalesce(json_type(view_json, '$.source_documents'), 'object') IN ('object', 'null')
                AND coalesce(json_type(view_json, '$.source_state'), 'object') IN ('object', 'null')
                AND NOT EXISTS (
                  SELECT 1 FROM json_each(view_json, '$.tracks') AS track
                  WHERE CASE WHEN track.type != 'object' THEN 1 ELSE
                      coalesce(json_type(view_json, '$.tracks[' || track.key || '].activities'), 'array') != 'array'
                    OR EXISTS (
                        SELECT 1 FROM json_each(view_json, '$.tracks[' || track.key || '].activities') AS activity
                      WHERE CASE WHEN activity.type != 'object' THEN 1 ELSE
                          coalesce(json_type(view_json, '$.tracks[' || track.key || '].activities[' || activity.key || '].facts'), 'array') != 'array'
                          OR EXISTS (SELECT 1 FROM json_each(view_json, '$.tracks[' || track.key || '].activities[' || activity.key || '].facts') AS fact
                                   WHERE fact.type != 'object') END
                    ) END
                )
              THEN json_object(
                'patient_id', json_extract(view_json, '$.patient_id'),
                'version', json_extract(view_json, '$.version'),
                'as_of', json_extract(view_json, '$.as_of'),
                'source_documents', json_extract(view_json, '$.source_documents'),
                'source_state', json_object('manifest', json_extract(view_json, '$.source_state.manifest'),
                  'historical_appointment_facts', json_extract(view_json, '$.source_state.historical_appointment_facts')),
                'tracks', json_array(json_object('activities', json_array(json_object('facts',
                  (SELECT json_group_array(json(fact.value))
                   FROM json_each(view_json, '$.tracks') AS track,
                          json_each(view_json, '$.tracks[' || track.key || '].activities') AS activity,
                          json_each(view_json, '$.tracks[' || track.key || '].activities[' || activity.key || '].facts') AS fact)
                ))))
              ) ELSE json(view_json) END AS evidence_json
        """.replace("view_json", ":body")
        with self._read() as db:
            try:
                db.execute("SELECT jsonb('{}')").fetchone()
            except sqlite3.OperationalError:
                # 旧SQLite没有二进制JSON树；完整流式路径保留原核验语义。
                for row in db.execute("SELECT * FROM published_view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,)):
                    yield {"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
                           "view": json.loads(row["view_json"]), "published_at": row["published_at"]}
                return
            if lazy:
                for row in db.execute("""SELECT id,source_revision,proposal_id,published_at,
                        CAST(view_json AS BLOB) AS original_body FROM published_view_snapshots
                        WHERE patient_id=? ORDER BY id""", (patient_id,)):
                    original = row["original_body"]
                    def load_view(body=original):
                        # 只有逐旧发布缓存未命中时才解析JSON树；摘要始终由
                        # 这份原始正文生成，不能用外部传入的指纹代替正文。
                        tree = db.execute("SELECT jsonb(?)", (body.decode("utf-8"),)).fetchone()[0]
                        return json.loads(db.execute(query, {"body": tree}).fetchone()["evidence_json"])
                    yield {"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
                           "original_body": original, "evidence_version": "published-evidence-1",
                           "load_view": load_view, "published_at": row["published_at"]}
                return
            for row in db.execute("SELECT id,source_revision,proposal_id,published_at,jsonb(view_json) AS evidence_body FROM published_view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,)):
                # 每份原页只解析一次，随后各路径共享同一二进制树；不同时持有全部历史。
                evidence = db.execute(query, {"body": row["evidence_body"]}).fetchone()
                yield {"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
                       "view": json.loads(evidence["evidence_json"]), "published_at": row["published_at"]}

    def proposal_history(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [{"proposal_id": row["proposal_id"], "source_revision": row["source_revision"],
                     "base_published_revision": row["base_published_revision"], "status": row["status"],
                     "created_at": row["created_at"], "decided_at": row["decided_at"],
                     "decision_note": row["decision_note"], "reviewer": row["reviewer"]}
                    for row in db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? ORDER BY created_at", (patient_id,))]

    def proposal_edits(self, patient_id: str, proposal_id: str | None = None) -> list[dict]:
        with self._read() as db:
            if proposal_id:
                rows = db.execute("SELECT * FROM proposal_edits WHERE patient_id=? AND proposal_id=? ORDER BY id", (patient_id, proposal_id))
            else:
                rows = db.execute("SELECT * FROM proposal_edits WHERE patient_id=? ORDER BY id", (patient_id,))
            return [dict(row) for row in rows]

    def approved_proposal_edits(self, patient_id: str) -> list[dict]:
        """只读已批准的人工改写，不为少量改写扫描全部大型提案内容。

        从编辑记录出发，再逐个核对其提案归属和批准状态；未审核、拒绝及
        其它患者的编辑均不能进入已发布展示。
        """
        with self._read() as db:
            return [dict(row) for row in db.execute("""
                SELECT edit.* FROM proposal_edits AS edit
                JOIN pathway_proposals AS proposal ON proposal.proposal_id=edit.proposal_id
                WHERE edit.patient_id=? AND proposal.patient_id=edit.patient_id
                    AND proposal.status='approved'
                ORDER BY edit.id
            """, (patient_id,))]

    def last_view(self, patient_id: str) -> dict | None:
        """Internal comparison snapshot; it may predate the current input state."""
        with self._read() as db:
            pending = db.execute("SELECT view_json FROM pathway_proposals WHERE patient_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1", (patient_id,)).fetchone()
            if pending:
                return json.loads(pending["view_json"])
            row = db.execute("SELECT view_json FROM view_snapshots WHERE patient_id=? ORDER BY id DESC LIMIT 1", (patient_id,)).fetchone()
            return json.loads(row[0]) if row else None

    def view_history(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [{"id": row["id"], "revision": row["revision"], "view": json.loads(row["view_json"]), "saved_at": row["saved_at"]} for row in db.execute("SELECT * FROM view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,))]

    def reset_patient(self, patient_id: str, *, preserve_demo_run: bool = False) -> None:
        """Reset one evaluation patient; retain shared cache and usage accounting."""
        with self._transaction() as db:
            for table in ("demo_step_receipts", "patient_contact_requests", "patient_notification_reads", "patient_notifications", "aliases", "source_extractions", "sources", "bindings", "deliveries", "delivery_attempts", "persistent_issues", "proposal_edits", "pathway_proposals", "published_view_snapshots", "view_snapshots", "patients"):
                db.execute(f"DELETE FROM {table} WHERE patient_id=?", (patient_id,))
            if not preserve_demo_run:
                db.execute("DELETE FROM demo_runs WHERE patient_id=?", (patient_id,))

    @staticmethod
    def _contact_dict(row) -> dict:
        item = dict(row)
        item["source_keys"] = json.loads(item.pop("source_keys_json"))
        context = item.pop("report_context_json", None)
        item["report_context"] = json.loads(context) if context else None
        medication = item.pop("medication_context_json", None)
        item["medication_context"] = json.loads(medication) if medication else None
        return item

    def contact_requests(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [self._contact_dict(row) for row in db.execute(
                "SELECT * FROM patient_contact_requests WHERE patient_id=? ORDER BY created_at DESC,request_id", (patient_id,))]

    def create_contact_request(self, patient_id: str, route: dict, activity_id: str | None, message: str) -> dict:
        with self._transaction() as db:
            patient = db.execute("SELECT published_view_json FROM patients WHERE patient_id=? AND published_view_json IS NOT NULL", (patient_id,)).fetchone()
            if not patient:
                raise ValueError("Your care pathway is not available yet.")
            report_context = route.get("report_context")
            medication_context = route.get("medication_context")
            # 所有联系入口都在保存事务内重验，普通回拨也不能沿用已失效的来源。
            from .contacts import validate_contact_request
            sources = self._source_history_db(db, patient_id)
            route = validate_contact_request(json.loads(patient["published_view_json"]), sources,
                route["route_id"], activity_id,
                report_id=report_context["report_id"] if report_context else None,
                report_revision=report_context.get("report_revision") if report_context else None,
                medication_gap_id=medication_context["gap_id"] if medication_context else None,
                medication_gap_revision=medication_context["gap_revision"] if medication_context else None,
                publication_ref=self._published_ref_db(db, patient_id))
            report_context = route.get("report_context")
            medication_context = route.get("medication_context")
            # Double-clicks and repeat submissions must not silently create a
            # queue of identical requests. A different message remains a new
            # product event rather than modifying an existing request.
            candidates = db.execute(
                "SELECT * FROM patient_contact_requests WHERE patient_id=? AND route_id=? AND COALESCE(activity_id,'')=COALESCE(?,'') AND message=? AND status='requested' ORDER BY created_at DESC",
                (patient_id, route["route_id"], activity_id, message))
            identity = lambda context: (context.get("report_id"), context.get("report_revision")) if context else None
            medication_identity = lambda context: (context.get("gap_id"), context.get("gap_revision")) if context else None
            duplicate = next((row for row in candidates
                              if identity(self._contact_dict(row)["report_context"]) == identity(report_context)
                              and medication_identity(self._contact_dict(row)["medication_context"]) == medication_identity(medication_context)), None)
            if duplicate:
                return {"request": self._contact_dict(duplicate), "created": False}
            request_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO patient_contact_requests(request_id,patient_id,route_id,service_name,activity_id,message,status,source_keys_json,report_context_json,medication_context_json,created_at) VALUES(?,?,?,?,?,?,'requested',?,?,?,?)",
                (request_id, patient_id, route["route_id"], route["service_name"], activity_id, message, _json(route["source_keys"]),
                 _json(report_context) if report_context else None, _json(medication_context) if medication_context else None, _now()))
            row = db.execute("SELECT * FROM patient_contact_requests WHERE request_id=?", (request_id,)).fetchone()
            return {"request": self._contact_dict(row), "created": True}

    def complete_contact_request(self, patient_id: str, request_id: str) -> dict:
        with self._transaction() as db:
            row = db.execute("SELECT * FROM patient_contact_requests WHERE patient_id=? AND request_id=?", (patient_id, request_id)).fetchone()
            if not row:
                raise ValueError("Contact request not found.")
            if row["status"] == "requested":
                db.execute("UPDATE patient_contact_requests SET status='handled',handled_at=? WHERE patient_id=? AND request_id=?", (_now(), patient_id, request_id))
            return self._contact_dict(db.execute("SELECT * FROM patient_contact_requests WHERE patient_id=? AND request_id=?", (patient_id, request_id)).fetchone())

    def fork(self) -> Store:
        """Create an independent in-memory snapshot for an evaluation branch."""
        destination = Store(":memory:")
        try:
            with self._read() as db:
                db.backup(destination._keeper)
            return destination
        except BaseException:
            destination.close()
            raise

    def list_patients(self) -> list[dict]:
        with self._read() as db:
            return [dict(row) for row in db.execute("SELECT patient_id,revision,history_completeness,created_at,updated_at,CASE WHEN view_json IS NOT NULL AND view_revision=revision THEN 1 ELSE 0 END AS has_current_view,CASE WHEN published_view_json IS NOT NULL THEN 1 ELSE 0 END AS has_published_view FROM patients ORDER BY patient_id")]

    def get_cached(self, cache_key: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT extraction_json,metrics_json FROM extraction_cache WHERE cache_key=?", (cache_key,)).fetchone()
            return {"extraction": json.loads(row[0]), "metrics": json.loads(row[1])} if row else None

    def put_cached(self, cache_key: str, extraction: dict, metrics: dict | None = None) -> None:
        if hasattr(extraction, "model_dump"):
            extraction = extraction.model_dump(mode="json")
        with self._transaction() as db:
            # One immutable answer is reused for one extraction-version key.
            db.execute("INSERT OR IGNORE INTO extraction_cache VALUES(?,?,?,?)", (cache_key, _json(extraction), _json(self._safe_metrics(metrics or {})), _now()))

    def replace_report_event_cache(self, cache_key: str, extraction: dict, metrics: dict | None = None) -> None:
        """只修复独立报告关系缓存；原始医疗提取仍保持不可覆盖。"""
        if not cache_key.startswith("report-events:"):
            raise ValueError("Only optional report-event metadata may replace a cached answer")
        if hasattr(extraction, "model_dump"):
            extraction = extraction.model_dump(mode="json")
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO extraction_cache VALUES(?,?,?,?)",
                       (cache_key, _json(extraction), _json(self._safe_metrics(metrics or {})), _now()))

    def save_extraction(self, patient_id: str, source_key: str, cache_key: str,
                        extraction: dict | None = None, metrics: dict | None = None) -> None:
        if extraction is not None:
            self.put_cached(cache_key, extraction, metrics)
        with self._transaction() as db:
            db.execute("INSERT INTO source_extractions VALUES(?,?,?) ON CONFLICT(patient_id,source_key) DO UPDATE SET cache_key=excluded.cache_key", (patient_id, source_key, cache_key))

    @classmethod
    def _safe_metrics(cls, value):
        sensitive = {"api_key", "apikey", "authorization", "password", "secret", "access_token", "refresh_token", "prompt", "request", "response", "sourcepayload", "content", "messages"}
        if isinstance(value, dict):
            return {key: cls._safe_metrics(item) for key, item in value.items() if key.lower().replace("-", "_") not in sensitive}
        if isinstance(value, list):
            return [cls._safe_metrics(item) for item in value]
        return value

    def add_call(self, patient_id: str | None = None, metrics: dict | None = None, **fields) -> int:
        if isinstance(patient_id, dict):
            if metrics is not None:
                raise ValueError("Supply metrics only once")
            metrics, patient_id = patient_id, None
        value = self._safe_metrics(dict(metrics or {}, **fields))
        with self._transaction() as db:
            cursor = db.execute("INSERT INTO calls(patient_id,metrics_json,created_at) VALUES(?,?,?)", (patient_id, _json(value), _now()))
            return cursor.lastrowid

    def get_calls(self, patient_id: str | None = None) -> list[dict]:
        with self._read() as db:
            rows = db.execute("SELECT * FROM calls ORDER BY id") if patient_id is None else db.execute("SELECT * FROM calls WHERE patient_id=? ORDER BY id", (patient_id,))
            return [dict(json.loads(row["metrics_json"]), id=row["id"], patient_id=row["patient_id"], created_at=row["created_at"]) for row in rows]

    def deliveries(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [{"delivery_id": row["delivery_id"], "received_at": row["received_at"], "request": json.loads(row["request_json"]), "result": json.loads(row["result_json"])} for row in db.execute("SELECT * FROM delivery_attempts WHERE patient_id=? ORDER BY id", (patient_id,))]

    def close(self):
        if self._keeper is not None:
            self._keeper.close()
            self._keeper = None
