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
                CREATE INDEX IF NOT EXISTS source_patient ON sources(patient_id);
                CREATE INDEX IF NOT EXISTS call_patient ON calls(patient_id);
                CREATE INDEX IF NOT EXISTS contact_patient ON patient_contact_requests(patient_id, created_at);
                CREATE INDEX IF NOT EXISTS snapshot_patient ON view_snapshots(patient_id);
                CREATE INDEX IF NOT EXISTS proposal_patient ON pathway_proposals(patient_id, status, created_at);
                CREATE INDEX IF NOT EXISTS published_snapshot_patient ON published_view_snapshots(patient_id, id);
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
            edit_columns = {row[1] for row in db.execute("PRAGMA table_info(proposal_edits)")}
            if "field" not in edit_columns:
                db.execute("ALTER TABLE proposal_edits ADD COLUMN field TEXT NOT NULL DEFAULT 'title'")
            if "note" not in edit_columns:
                db.execute("ALTER TABLE proposal_edits ADD COLUMN note TEXT NOT NULL DEFAULT ''")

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
               history_completeness: str = "full", preserve_view: bool = False) -> dict:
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
            db.execute("INSERT INTO delivery_attempts(patient_id,delivery_id,received_at,request_json,result_json) VALUES(?,?,?,?,?)", (patient_id, delivery_id, received_at, body_json, _json(result)))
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

    def save_view(self, patient_id: str, base_revision: int, view: dict) -> bool:
        encoded = _json(view)
        with self._transaction() as db:
            cursor = db.execute("UPDATE patients SET view_json=?,view_revision=?,published_view_json=?,published_revision=?,published_proposal_id=NULL WHERE patient_id=? AND revision=?", (encoded, base_revision, encoded, base_revision, patient_id, base_revision))
            accepted = cursor.rowcount == 1
            if accepted:
                db.execute("INSERT INTO view_snapshots(patient_id,revision,view_json,saved_at) VALUES(?,?,?,?)", (patient_id, base_revision, encoded, _now()))
                db.execute("UPDATE pathway_proposals SET view_json=? WHERE patient_id=? AND source_revision=? AND status='pending'",
                           (encoded, patient_id, base_revision))
            return accepted

    def latest_view(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT view_json FROM patients WHERE patient_id=? AND view_revision=revision", (patient_id,)).fetchone()
            return json.loads(row[0]) if row and row[0] else None

    def save_proposal(self, patient_id: str, source_revision: int, view: dict) -> str:
        """Save one candidate pathway while retaining the last published view."""
        encoded = _json(view)
        proposal_id = str(uuid.uuid4())
        with self._transaction() as db:
            patient = db.execute("SELECT revision,view_revision,published_revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            if not patient or patient["revision"] != source_revision:
                raise ValueError("The source revision changed before the proposal was saved.")
            db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE patient_id=? AND status='pending'", (_now(), patient_id))
            db.execute("INSERT INTO pathway_proposals(proposal_id,patient_id,source_revision,base_published_revision,view_json,status,created_at) VALUES(?,?,?,?,?,'pending',?)",
                       (proposal_id, patient_id, source_revision, patient["published_revision"] or patient["view_revision"], encoded, _now()))
        return proposal_id

    def update_proposal_view(self, patient_id: str, proposal_id: str, view: dict) -> bool:
        with self._transaction() as db:
            proposal = db.execute("SELECT source_revision FROM pathway_proposals WHERE patient_id=? AND proposal_id=? AND status='pending'",
                                  (patient_id, proposal_id)).fetchone()
            if not proposal:
                return False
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

    def published_view(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT published_view_json FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            return json.loads(row[0]) if row and row[0] else None

    def publication_state(self, patient_id: str) -> dict:
        """Poll publication metadata without decoding any medical view or proposal."""
        with self._read() as db:
            row = db.execute("""SELECT published_revision,
                    CASE WHEN published_view_json IS NOT NULL THEN 1 ELSE 0 END AS has_published_view,
                    EXISTS(SELECT 1 FROM pathway_proposals proposal
                        WHERE proposal.patient_id=patients.patient_id AND proposal.status='pending') AS review_pending
                FROM patients WHERE patient_id=?""", (patient_id,)).fetchone()
            return {"version": row["published_revision"] if row else None,
                    "has_published_view": bool(row and row["has_published_view"]),
                    "review_pending": bool(row and row["review_pending"])}

    def pending_proposal(self, patient_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1", (patient_id,)).fetchone()
            return dict(row, view=json.loads(row["view_json"])) if row else None

    def proposal(self, proposal_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute("SELECT * FROM pathway_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
            return dict(row, view=json.loads(row["view_json"])) if row else None

    def decide_proposal(self, patient_id: str, proposal_id: str, decision: str, note: str | None = None, reviewer: str | None = None) -> dict:
        if decision not in {"approved", "rejected"}:
            raise ValueError("Unknown proposal decision")
        error = None
        result = None
        with self._transaction() as db:
            patient = db.execute("SELECT revision,view_revision,published_revision FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
            proposal = db.execute("SELECT * FROM pathway_proposals WHERE patient_id=? AND proposal_id=?", (patient_id, proposal_id)).fetchone()
            if not proposal:
                error = "The pathway proposal was not found for this patient."
            elif proposal["status"] != "pending":
                error = "This pathway proposal has already been decided or replaced."
            elif not patient or proposal["source_revision"] != patient["revision"]:
                db.execute("UPDATE pathway_proposals SET status='superseded',decided_at=? WHERE proposal_id=?", (_now(), proposal_id))
                error = "This proposal is out of date because newer source information has arrived."
            else:
                decided_at = _now()
                view = json.loads(proposal["view_json"]) if decision == "approved" else None
                if decision == "approved":
                    db.execute("UPDATE patients SET view_json=?,view_revision=?,published_view_json=?,published_revision=?,published_proposal_id=?,updated_at=? WHERE patient_id=?",
                               (proposal["view_json"], proposal["source_revision"], proposal["view_json"], proposal["source_revision"], proposal_id, decided_at, patient_id))
                    db.execute("INSERT INTO view_snapshots(patient_id,revision,view_json,saved_at) VALUES(?,?,?,?)",
                               (patient_id, proposal["source_revision"], proposal["view_json"], decided_at))
                    db.execute("INSERT INTO published_view_snapshots(patient_id,source_revision,proposal_id,view_json,published_at) VALUES(?,?,?,?,?)",
                               (patient_id, proposal["source_revision"], proposal_id, proposal["view_json"], decided_at))
                db.execute("UPDATE pathway_proposals SET status=?,decided_at=?,decision_note=?,reviewer=? WHERE proposal_id=?",
                           (decision, decided_at, note, reviewer, proposal_id))
                result = {"proposal_id": proposal_id, "status": decision, "decided_at": decided_at, "reviewer": reviewer, "view": view}
        if error:
            raise ValueError(error)
        return result

    def published_history(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [{"id": row["id"], "revision": row["source_revision"], "proposal_id": row["proposal_id"],
                     "view": json.loads(row["view_json"]), "published_at": row["published_at"]}
                    for row in db.execute("SELECT * FROM published_view_snapshots WHERE patient_id=? ORDER BY id", (patient_id,))]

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

    def reset_patient(self, patient_id: str) -> None:
        """Reset one evaluation patient; retain shared cache and usage accounting."""
        with self._transaction() as db:
            for table in ("patient_contact_requests", "aliases", "source_extractions", "sources", "bindings", "deliveries", "delivery_attempts", "persistent_issues", "proposal_edits", "pathway_proposals", "published_view_snapshots", "view_snapshots", "patients"):
                db.execute(f"DELETE FROM {table} WHERE patient_id=?", (patient_id,))

    @staticmethod
    def _contact_dict(row) -> dict:
        item = dict(row)
        item["source_keys"] = json.loads(item.pop("source_keys_json"))
        return item

    def contact_requests(self, patient_id: str) -> list[dict]:
        with self._read() as db:
            return [self._contact_dict(row) for row in db.execute(
                "SELECT * FROM patient_contact_requests WHERE patient_id=? ORDER BY created_at DESC,request_id", (patient_id,))]

    def create_contact_request(self, patient_id: str, route: dict, activity_id: str | None, message: str) -> dict:
        with self._transaction() as db:
            if not db.execute("SELECT 1 FROM patients WHERE patient_id=? AND published_view_json IS NOT NULL", (patient_id,)).fetchone():
                raise ValueError("Your care pathway is not available yet.")
            # Double-clicks and repeat submissions must not silently create a
            # queue of identical requests. A different message remains a new
            # product event rather than modifying an existing request.
            duplicate = db.execute(
                "SELECT * FROM patient_contact_requests WHERE patient_id=? AND route_id=? AND COALESCE(activity_id,'')=COALESCE(?,'') AND message=? AND status='requested' ORDER BY created_at DESC LIMIT 1",
                (patient_id, route["route_id"], activity_id, message)).fetchone()
            if duplicate:
                return {"request": self._contact_dict(duplicate), "created": False}
            request_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO patient_contact_requests(request_id,patient_id,route_id,service_name,activity_id,message,status,source_keys_json,created_at) VALUES(?,?,?,?,?,?,'requested',?,?)",
                (request_id, patient_id, route["route_id"], route["service_name"], activity_id, message, _json(route["source_keys"]), _now()))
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
