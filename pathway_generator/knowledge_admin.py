"""Isolated draft editing and read-only previews for the maintained knowledge."""
from __future__ import annotations

from copy import deepcopy
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .config import ROOT, configuration_value
from .knowledge_matching import match_legacy_knowledge, legacy_knowledge_context
from .patient_explanations import _validated_catalog, load_patient_explanations
from .knowledge_publication import (KnowledgeSnapshotStore, PublishedRevisionConflict,
                                    load_published_knowledge_snapshot)


EXPLANATIONS_PATH = ROOT / "data" / "knowledge" / "patient-explanations-v1.json"
LINK_CATALOG_PATH = ROOT / "data" / "knowledge" / "catalog-v0.2.json"
_AUDIENCES = {"patient", "caregiver", "professional"}


def default_database_path() -> Path:
    configured = configuration_value("PATHWAY_KNOWLEDGE_ADMIN_DATABASE")
    path = Path(configured) if configured else ROOT / ".runtime" / "knowledge-admin.sqlite3"
    return path if path.is_absolute() else ROOT / path


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _catalogs() -> tuple[dict, dict]:
    return load_patient_explanations(EXPLANATIONS_PATH), _read_json(LINK_CATALOG_PATH)


def _kind(entry: dict) -> str:
    return "explanation" if entry.get("explanationId") else "link"


def _identifier(entry: dict) -> str:
    return str(entry.get("explanationId") or entry.get("knowledgeId") or "")


def _publication_status(entry: dict, kind: str | None = None) -> str:
    """外链的来源核验状态与发布生命周期是两件事。"""
    if (kind or _kind(entry)) == "link":
        return entry.get("publicationState") or ("retired" if entry.get("status") == "retired" else "active")
    return entry.get("status", "active")


def _publication_candidate(entry: dict) -> dict:
    """草稿身份不进入正式目录；发布和预览使用同一候选内容。"""
    candidate = deepcopy(entry)
    if _kind(candidate) == "explanation":
        candidate["status"] = "active"
    else:
        candidate["publicationState"] = "active"
        if candidate.get("status") in {"draft", "retired"}:
            candidate.pop("status")
    return candidate


def _merge_sources(base_sources: list[dict], draft_sources: list[dict]) -> tuple[list[dict], list[str]]:
    merged: dict[str, dict] = {}
    issues: list[str] = []
    for source in base_sources:
        if isinstance(source, dict) and isinstance(source.get("sourceId"), str):
            merged[source["sourceId"]] = deepcopy(source)
    seen = set()
    for source in draft_sources:
        if not isinstance(source, dict) or not isinstance(source.get("sourceId"), str) or not source["sourceId"].strip():
            issues.append("Each source needs a source ID.")
            continue
        source_id = source["sourceId"]
        if source_id in seen:
            issues.append(f"Source ID '{source_id}' is repeated in this draft.")
            continue
        seen.add(source_id)
        if source_id in merged and merged[source_id] != source:
            issues.append(f"Source ID '{source_id}' conflicts with a published source. Use its existing details or choose a new ID.")
            continue
        merged[source_id] = deepcopy(source)
    return list(merged.values()), issues


def _draft_issues(entry: dict, sources: list[dict], source_issues: list[str], store: "DraftStore") -> list[str]:
    issues = list(source_issues)
    kind = _kind(entry)
    identifier = _identifier(entry)
    if not identifier:
        issues.append("This item needs a stable ID before it can be previewed.")
    published_explanations, published_links = store.current_catalogs()
    if identifier:
        existing = { _identifier(row) for row in published_explanations.get("entries", []) }
        existing.update(_identifier(row) for row in published_links.get("entries", []))
        published = store.snapshots.item(identifier)
        if identifier in existing and not published:
            issues.append("This ID is already used by a published item.")

    source_ids = {row.get("sourceId") for row in sources if isinstance(row, dict)}
    raw_refs = entry.get("sourceIds") if kind == "explanation" else [entry.get("sourceId")]
    if not isinstance(raw_refs, list):
        raw_refs = []
    if not raw_refs:
        issues.append("Add at least one source before previewing this item.")
    for source_id in raw_refs:
        if not isinstance(source_id, str) or source_id not in source_ids:
            issues.append(f"Referenced source '{source_id or '(missing)'}' is not available in this draft.")

    if kind == "explanation":
        if entry.get("catalogId") not in (None, "patient-explanations"):
            issues.append("This explanation has an unexpected catalog ID.")
        if entry.get("patientSpecificAdvice", False) is not False:
            issues.append("Knowledge entries cannot add patient-specific advice.")
        if not isinstance(entry.get("matching", {}), dict):
            issues.append("Matching settings must be an object.")
        audiences = entry.get("audiences", ["patient"])
        if not isinstance(audiences, list) or not audiences or not set(audiences).issubset(_AUDIENCES):
            issues.append("Choose at least one supported audience.")
        elif isinstance(entry.get("contentBlocks"), list):
            for audience in audiences:
                if not any(audience in block.get("audiences", audiences) for block in entry["contentBlocks"] if isinstance(block, dict)):
                    issues.append(f"Add content for the selected {audience} audience, or remove that audience from the article.")
        try:
            candidate = {
                "catalogId": "patient-explanations", "version": "draft", "language": "en",
                "reviewedAt": "draft", "policy": {},
                "sources": [source for source in sources if isinstance(source, dict) and source.get("sourceId") in raw_refs],
                "entries": [{**_publication_candidate(entry), "explanationId": identifier or "draft"}],
            }
            _validated_catalog(json.dumps(candidate, ensure_ascii=False).encode("utf-8"))
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            message = str(exc)
            if message not in issues:
                issues.append(message)
    else:
        if entry.get("contentMode") != "original_publisher_link":
            issues.append("External links must use the original-publisher-link content type.")
        if not isinstance(entry.get("matching", {}), dict):
            issues.append("Matching settings must be an object.")
        source = next((row for row in sources if isinstance(row, dict) and row.get("sourceId") == entry.get("sourceId")), None)
        if source:
            for field in ("title", "publisherDisplay", "url", "sourceLanguage"):
                if not isinstance(source.get(field), str) or not source[field].strip():
                    issues.append(f"The linked source needs {field} before preview.")
            if isinstance(source.get("url"), str) and not source["url"].startswith("https://"):
                issues.append("External source links must use HTTPS.")
        if entry.get("patientSpecificAdvice", False) is not False:
            issues.append("Knowledge entries cannot add patient-specific advice.")
    return list(dict.fromkeys(issues))


def _row(entry: dict, revision: int, dirty: bool, kind: str, status: str | None = None,
         updated_at: str | None = None) -> dict:
    audiences = entry.get("audiences")
    if not isinstance(audiences, list):
        audiences = [entry.get("audience")] if entry.get("audience") else ["patient"]
    if kind == "link":
        audiences = ["patient"]
    tags = entry.get("topicTags", [])
    return {"id": _identifier(entry), "revision": revision, "title": entry.get("title") or entry.get("displayTitle") or "Untitled knowledge",
            "kind": kind, "audiences": audiences, "status": status or entry.get("status") or entry.get("publicationState") or "active",
            "topicTags": tags if isinstance(tags, list) else [], "dirty": dirty, "updated_at": updated_at}


def _entry_with_id(entry: dict, kind: str) -> dict:
    result = deepcopy(entry)
    field = "explanationId" if kind == "explanation" else "knowledgeId"
    if not result.get(field):
        result[field] = ("explanation-" if kind == "explanation" else "knowledge-") + uuid4().hex
    if kind == "explanation":
        result.setdefault("version", "0.1.0")
        result.setdefault("status", "active")
        result.setdefault("patientSpecificAdvice", False)
    else:
        result.setdefault("version", "0.1.0")
        result.setdefault("contentMode", "original_publisher_link")
    return result


class DraftStore:
    def __init__(self, path: str | Path | None = None, *, explanations: dict | None = None,
                 link_catalog: dict | None = None):
        self.path = str(path if path is not None else default_database_path())
        self._memory_uri = self.path == ":memory:"
        self._keeper = None
        if self._memory_uri:
            self.path = f"file:knowledge-draft-{uuid4().hex}?mode=memory&cache=shared"
            self._keeper = sqlite3.connect(self.path, uri=True, check_same_thread=False)
        self.explanations = deepcopy(explanations) if explanations is not None else load_patient_explanations(EXPLANATIONS_PATH)
        self.link_catalog = deepcopy(link_catalog) if link_catalog is not None else _read_json(LINK_CATALOG_PATH)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_drafts (
                knowledge_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL CHECK(kind IN ('explanation','link')),
                revision INTEGER NOT NULL,
                entry_json TEXT NOT NULL,
                sources_json TEXT NOT NULL,
                base_entry_json TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            db.execute("ALTER TABLE knowledge_drafts ADD COLUMN base_published_revision TEXT") if "base_published_revision" not in {row[1] for row in db.execute("PRAGMA table_info(knowledge_drafts)")} else None
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_draft_revisions (
                knowledge_id TEXT PRIMARY KEY, revision INTEGER NOT NULL)""")
            db.execute("""INSERT INTO knowledge_draft_revisions(knowledge_id,revision)
                SELECT knowledge_id,revision FROM knowledge_drafts WHERE TRUE
                ON CONFLICT(knowledge_id) DO UPDATE SET revision=MAX(revision,excluded.revision)""")
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_save_receipts (
                operation_id TEXT PRIMARY KEY,
                request_hash TEXT NOT NULL,
                knowledge_id TEXT NOT NULL,
                response_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        self.snapshots = KnowledgeSnapshotStore(self.path, explanations=self.explanations, links=self.link_catalog)

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10, uri=self._memory_uri)

    def _base(self, identifier: str) -> tuple[str, dict, list[dict]] | None:
        return self.snapshots.item(identifier)

    def current_catalogs(self) -> tuple[dict, dict]:
        snapshot = self.snapshots.current()
        return snapshot["explanations"], snapshot["links"]

    @staticmethod
    def _decode(row) -> dict:
        return {"id": row[0], "kind": row[1], "revision": row[2], "entry": json.loads(row[3]),
                "sources": json.loads(row[4]), "base": json.loads(row[5]) if row[5] else None, "updated_at": row[6],
                "base_published_revision": row[7] if len(row) > 7 else None, "is_draft": True}

    def _state(self, db, identifier: str) -> tuple[dict | None, int, dict]:
        """草稿、删除版本和正式目录必须来自同一次数据库快照。"""
        snapshot_row = db.execute("""SELECT s.snapshot_id,s.parent_snapshot_id,s.published_at,s.note,s.explanations_json,s.links_json
            FROM knowledge_snapshots s JOIN knowledge_snapshot_current c ON c.snapshot_id=s.snapshot_id
            WHERE c.singleton=1""").fetchone()
        snapshot = self.snapshots._decode(snapshot_row)
        row = db.execute("SELECT knowledge_id,kind,revision,entry_json,sources_json,base_entry_json,updated_at,base_published_revision FROM knowledge_drafts WHERE knowledge_id=?", (identifier,)).fetchone()
        counter = db.execute("SELECT revision FROM knowledge_draft_revisions WHERE knowledge_id=?", (identifier,)).fetchone()
        revision = counter[0] if counter else 0
        if row:
            return self._decode(row), revision, snapshot
        published = self.snapshots.item(identifier, snapshot)
        if not published:
            return None, revision, snapshot
        kind, entry, sources = published
        return {"id": identifier, "kind": kind, "revision": revision, "entry": entry,
                "sources": sources, "base": deepcopy(entry), "updated_at": None,
                "base_published_revision": self.snapshots.item_revision(identifier, snapshot), "is_draft": False}, revision, snapshot

    def get(self, identifier: str) -> dict | None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            return self._state(db, identifier)[0]

    def list(self, *, query: str = "", audience: str = "", kind: str = "") -> list[dict]:
        current_snapshot = self.snapshots.current()
        published_explanations, published_links = current_snapshot["explanations"], current_snapshot["links"]
        published = []
        for entry in published_explanations.get("entries", []):
            published.append((_identifier(entry), "explanation", entry, entry.get("status", "active")))
        for entry in published_links.get("entries", []):
            published.append((_identifier(entry), "link", entry, entry.get("publicationState", "active")))
        identifiers = {row[0] for row in published}
        published_times = {identifier: self.snapshots.item_updated_at(identifier) for identifier in identifiers}
        draft_rows = []
        with closing(self._connect()) as db, db:
            rows = db.execute("SELECT knowledge_id,kind,revision,entry_json,sources_json,base_entry_json,updated_at,base_published_revision FROM knowledge_drafts ORDER BY knowledge_id").fetchall()
        drafts = {row[0]: self._decode(row) for row in rows}
        for identifier, entry_kind, entry, status in published:
            draft = drafts.pop(identifier, None)
            selected = draft["entry"] if draft else entry
            selected_kind = draft["kind"] if draft else entry_kind
            if kind and kind != selected_kind:
                continue
            row = _row(selected, draft["revision"] if draft else 0, bool(draft), selected_kind,
                       "draft changes" if draft else status,
                       draft["updated_at"] if draft else published_times.get(identifier))
            if audience and audience not in row["audiences"]:
                continue
            if query and query.casefold() not in json.dumps(selected, ensure_ascii=False).casefold():
                continue
            draft_rows.append(row)
        for identifier, draft in drafts.items():
            if kind and kind != draft["kind"]:
                continue
            row = _row(draft["entry"], draft["revision"], True, draft["kind"], "draft", draft["updated_at"])
            if audience and audience not in row["audiences"]:
                continue
            if query and query.casefold() not in json.dumps(draft["entry"], ensure_ascii=False).casefold():
                continue
            draft_rows.append(row)
        return sorted(draft_rows, key=lambda item: (item["title"].casefold(), item["id"]))

    def save(self, identifier: str, kind: str, entry: dict, sources: list[dict] | None, base_revision: int | None,
             expected_published_revision: str | None = None) -> dict:
        detail = self._write_draft("save", identifier, kind, entry, sources, base_revision, expected_published_revision)
        return {"id": identifier, "kind": detail["kind"], "revision": detail["revision"], "entry": detail["entry"],
                "sources": detail["sources"], "base": detail["base"], "updated_at": detail["updated_at"],
                "base_published_revision": detail["base_published_revision"], "is_draft": True}

    def create_draft(self, kind: str, entry: dict, sources: list[dict], operation_id: str | None = None) -> dict:
        return self._write_draft("create", None, kind, entry, sources, None, None, operation_id)

    def save_detail(self, identifier: str, entry: dict, sources: list[dict] | None, base_revision: int | None,
                    expected_published_revision: str, operation_id: str | None = None) -> dict:
        return self._write_draft("save", identifier, None, entry, sources, base_revision, expected_published_revision, operation_id)

    def resolve_conflict(self, identifier: str, entry: dict, sources: list[dict], expected_draft_revision: int,
                         expected_published_revision: str | None, operation_id: str) -> dict:
        return self._write_draft("resolve", identifier, None, entry, sources, expected_draft_revision,
                                 expected_published_revision, operation_id)

    @staticmethod
    def _record_save_receipt(db, operation_id: str, request_hash: str, identifier: str, response: dict):
        db.execute("INSERT INTO knowledge_save_receipts(operation_id,request_hash,knowledge_id,response_json) VALUES(?,?,?,?)",
                   (operation_id, request_hash, identifier, json.dumps(response, ensure_ascii=False, sort_keys=True)))

    def _write_draft(self, mode: str, identifier: str | None, kind: str | None, entry: dict,
                     sources: list[dict] | None, base_revision: int | None,
                     expected_published_revision: str | None, operation_id: str | None = None) -> dict:
        # 使用原请求计算指纹；新文章的随机编号必须在查询收据后再分配。
        request_hash = sha256(json.dumps({"mode": mode, "identifier": identifier, "kind": kind, "entry": entry,
            "sources": sources, "base_revision": base_revision, "published_revision": expected_published_revision},
            ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        if operation_id is not None and (not operation_id.strip() or len(operation_id) > 200):
            raise ValueError("The save operation ID must contain 1 to 200 characters.")
        supplied_sources = sources is not None
        submitted_sources = sources or []
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if operation_id is not None:
                receipt = db.execute("SELECT request_hash,response_json FROM knowledge_save_receipts WHERE operation_id=?", (operation_id,)).fetchone()
                if receipt:
                    if receipt[0] != request_hash:
                        raise SaveOperationConflict()
                    response = json.loads(receipt[1])
                    response["save_receipt"]["replayed"] = True
                    return response
            source_ids = set()
            for source in submitted_sources:
                if not isinstance(source, dict) or not isinstance(source.get("sourceId"), str) or not source["sourceId"].strip():
                    raise ValueError("Each source needs a source ID.")
                if source["sourceId"] in source_ids:
                    raise ValueError("Source IDs must be unique within this item.")
                source_ids.add(source["sourceId"])
            if mode == "create":
                entry = _entry_with_id(entry, kind)
                identifier = _identifier(entry)
            current, last_revision, snapshot = self._state(db, identifier)
            published = self.snapshots.item(identifier, snapshot)
            published_revision = self.snapshots.item_revision(identifier, snapshot)
            has_draft = bool(current and current["is_draft"])
            kind = kind or (current["kind"] if current else _kind(entry))
            entry = _entry_with_id(entry, kind)
            if _identifier(entry) != identifier:
                raise ValueError("The item ID cannot be changed while editing.")
            if mode == "create":
                if current or last_revision:
                    raise RevisionConflict(last_revision, draft_missing=current is None)
            elif mode == "resolve":
                if current is None and not last_revision:
                    raise KeyError(identifier)
                if base_revision != last_revision:
                    raise RevisionConflict(last_revision, draft_missing=current is None)
                # null只表示比较时明确看到没有正式文章，不代表忽略正式版检查。
                expected = published_revision if expected_published_revision is None and published is None else expected_published_revision
                if expected != published_revision:
                    raise PublishedRevisionConflict(published_revision, snapshot["snapshot_id"])
            else:
                if base_revision != last_revision and not (base_revision is None and last_revision == 0):
                    raise RevisionConflict(last_revision, draft_missing=current is None and bool(last_revision))
                # 删除的新草稿只能通过显式的比较／重建操作恢复，不能由普通保存复活。
                if current is None and last_revision:
                    raise RevisionConflict(last_revision, draft_missing=True)
                if (current or expected_published_revision is not None) and expected_published_revision != published_revision:
                    raise PublishedRevisionConflict(published_revision, snapshot["snapshot_id"])
                if has_draft and current["base_published_revision"] != published_revision:
                    raise PublishedRevisionConflict(published_revision, snapshot["snapshot_id"])
            if current:
                if current["kind"] != kind:
                    raise ValueError("The item type cannot be changed while editing.")
                previous_sources = current["sources"]
                base_entry = current["base"]
            else:
                base_entry, previous_sources = None, []
            if mode == "resolve":
                base_entry = deepcopy(published[1]) if published else None
            revision = last_revision + 1
            source_map = ({item["sourceId"]: deepcopy(item) for item in previous_sources
                           if isinstance(item, dict) and isinstance(item.get("sourceId"), str)}
                          if not supplied_sources else {})
            for source in submitted_sources:
                if isinstance(source, dict) and isinstance(source.get("sourceId"), str):
                    source_id = source["sourceId"]
                    source_map[source_id] = {**source_map.get(source_id, {}), **deepcopy(source)}
            saved_sources = list(source_map.values())
            base_published_revision = (current.get("base_published_revision") if has_draft and mode != "resolve" else published_revision) or published_revision
            db.execute("""INSERT INTO knowledge_drafts(knowledge_id,kind,revision,entry_json,sources_json,base_entry_json,updated_at,base_published_revision)
                VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP,?)
                ON CONFLICT(knowledge_id) DO UPDATE SET kind=excluded.kind,revision=excluded.revision,
                entry_json=excluded.entry_json,sources_json=excluded.sources_json,base_entry_json=excluded.base_entry_json,
                base_published_revision=excluded.base_published_revision,updated_at=CURRENT_TIMESTAMP""",
                (identifier, kind, revision, json.dumps(entry, ensure_ascii=False, sort_keys=True),
                 json.dumps(saved_sources, ensure_ascii=False, sort_keys=True),
                 json.dumps(base_entry, ensure_ascii=False, sort_keys=True) if base_entry is not None else None,
                 base_published_revision))
            db.execute("""INSERT INTO knowledge_draft_revisions(knowledge_id,revision) VALUES(?,?)
                ON CONFLICT(knowledge_id) DO UPDATE SET revision=excluded.revision""", (identifier, revision))
            saved = self._state(db, identifier)[0]
            response = self._detail_from_state(identifier, saved, snapshot)
            if operation_id is not None:
                response["save_receipt"] = {"operation_id": operation_id, "replayed": False}
                self._record_save_receipt(db, operation_id, request_hash, identifier, response)
            return response

    def detail(self, identifier: str) -> dict | None:
        return self.read_detail(identifier)[0]

    def read_detail(self, identifier: str) -> tuple[dict | None, dict | None]:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            draft, revision, current_snapshot = self._state(db, identifier)
            if draft:
                return self._detail_from_state(identifier, draft, current_snapshot), None
            missing = ({"code": "draft_revision_conflict",
                        "message": "This unpublished draft was removed. Your local edits have not been saved.",
                        "draft_missing": True, "current_revision": revision, "current_published_revision": None}
                       if revision else None)
            return None, missing

    def _detail_from_state(self, identifier: str, draft: dict, current_snapshot: dict) -> dict:
        published = self.snapshots.item(identifier, current_snapshot)
        published_entry = published[1] if published else None
        return {"revision": draft["revision"], "entry": draft["entry"], "sources": draft["sources"],
                "dirty": draft["is_draft"],
                "kind": draft["kind"], "base": draft["base"], "updated_at": draft["updated_at"],
                "base_published_revision": draft["base_published_revision"],
                "published_revision": self.snapshots.item_revision(identifier, current_snapshot),
                "published_snapshot_id": current_snapshot["snapshot_id"],
                "published_version": published_entry.get("version") if published_entry else None,
                "published_entry": deepcopy(published_entry),
                "published_sources": deepcopy(published[2] if published else []),
                "status": _publication_status(published_entry, draft["kind"]) if published_entry else "draft"}

    def publish(self, identifier: str, base_revision: int, base_published_revision: str | None, note: str = "") -> dict:
        draft = self.get(identifier)
        if not draft:
            raise KeyError(identifier)
        if draft["revision"] != base_revision:
            raise RevisionConflict(draft["revision"])
        expected_base = base_published_revision if base_published_revision is not None else draft["base_published_revision"]
        if expected_base != draft["base_published_revision"]:
            raise PublishedRevisionConflict(self.snapshots.item_revision(identifier), self.snapshots.current()["snapshot_id"])
        entry = _publication_candidate(draft["entry"])
        if draft["kind"] == "explanation":
            source_ids = set(entry.get("sourceIds", []))
        else:
            source_ids = {entry.get("sourceId")}
        sources = [source for source in draft["sources"] if source.get("sourceId") in source_ids]
        issues = _draft_issues(entry, sources, [], self)
        if issues:
            raise ValueError(" ".join(issues))
        result = self.snapshots.publish(identifier, draft["kind"], entry, sources,
                                        base_published_revision if base_published_revision is not None else draft["base_published_revision"], note)
        with closing(self._connect()) as db, db:
            # 发布只消费确认的草稿版本。发布期间保存的新改动必须保留。
            deleted = db.execute("DELETE FROM knowledge_drafts WHERE knowledge_id=? AND revision=?", (identifier, base_revision))
            if deleted.rowcount:
                db.execute("UPDATE knowledge_draft_revisions SET revision=MAX(revision,?) WHERE knowledge_id=?", (base_revision + 1, identifier))
            published_revision = self.snapshots.item_revision(identifier, self.snapshots.by_id(result["snapshot_id"]))
            db.execute("""UPDATE knowledge_drafts SET base_entry_json=?,base_published_revision=?
                WHERE knowledge_id=? AND revision>? AND base_published_revision=?""",
                (json.dumps(entry, ensure_ascii=False, sort_keys=True), published_revision,
                 identifier, base_revision, expected_base))
        return result

    def restore(self, identifier: str, snapshot_id: str, base_published_revision: str | None, note: str = "Restored an earlier published version") -> dict:
        if (self.get(identifier) or {}).get("is_draft"):
            raise ValueError("This item has unpublished draft changes. Publish or discard them before restoring an earlier version.")
        return self.snapshots.restore(identifier, snapshot_id, base_published_revision, note)

    def retire(self, identifier: str, base_published_revision: str | None, note: str = "Knowledge item retired") -> dict:
        if (self.get(identifier) or {}).get("is_draft"):
            raise ValueError("This item has unpublished draft changes. Publish or discard them before retiring it.")
        return self.snapshots.retire(identifier, base_published_revision, note)

    def discard(self, identifier: str, base_revision: int) -> bool:
        """只丢弃用户确认的草稿，不覆盖其它窗口刚保存的版本。"""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT revision FROM knowledge_drafts WHERE knowledge_id=?", (identifier,)).fetchone()
            if not row:
                counter = db.execute("SELECT revision FROM knowledge_draft_revisions WHERE knowledge_id=?", (identifier,)).fetchone()
                current_revision = counter[0] if counter else 0
                if base_revision != current_revision:
                    raise RevisionConflict(current_revision)
                return False
            if row[0] != base_revision:
                raise RevisionConflict(row[0])
            db.execute("DELETE FROM knowledge_drafts WHERE knowledge_id=? AND revision=?", (identifier, base_revision))
            db.execute("UPDATE knowledge_draft_revisions SET revision=MAX(revision,?) WHERE knowledge_id=?", (base_revision + 1, identifier))
        return True


class RevisionConflict(Exception):
    def __init__(self, current_revision: int, *, draft_missing: bool = False):
        self.current_revision = current_revision
        self.draft_missing = draft_missing


class SaveOperationConflict(Exception):
    pass


class DraftSave(BaseModel):
    model_config = ConfigDict(extra="allow")
    base_revision: int | None = None
    base_published_revision: str
    entry: dict[str, Any]
    sources: list[dict[str, Any]] | None = None
    operation_id: str | None = Field(default=None, min_length=1, max_length=200, pattern=r"\S")


class DraftCreate(BaseModel):
    model_config = ConfigDict(extra="allow")
    entry: dict[str, Any]
    sources: list[dict[str, Any]] = Field(default_factory=list)
    kind: str = "explanation"
    operation_id: str | None = Field(default=None, min_length=1, max_length=200, pattern=r"\S")


class DraftResolve(BaseModel):
    operation_id: str = Field(min_length=1, max_length=200, pattern=r"\S")
    expected_draft_revision: int = Field(ge=0)
    expected_published_revision: str | None
    entry: dict[str, Any]
    sources: list[dict[str, Any]]


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    entry: dict[str, Any]
    sources: list[dict[str, Any]] = Field(default_factory=list)
    kind: str = "explanation"


class PublishRequest(BaseModel):
    base_revision: int
    base_published_revision: str | None = None
    note: str = ""


class RestoreRequest(BaseModel):
    snapshot_id: str
    base_published_revision: str | None = None
    note: str = "Restored an earlier published version"


class RetireRequest(BaseModel):
    base_revision: int | None = None
    base_published_revision: str | None = None
    note: str = "Knowledge item retired"


class DiscardRequest(BaseModel):
    base_revision: int


def _preview_matches(published_views: list[dict], entry: dict, sources: list[dict], store: DraftStore) -> dict:
    errors = _draft_issues(entry, sources, [], store)
    if errors:
        return {"issues": errors, "matches": [], "non_matches": []}
    # 只比较正式目录与当前候选，不把其它尚未发布的草稿混入影响范围。
    explanations, links = map(deepcopy, store.current_catalogs())
    kind = _kind(entry)
    if kind == "explanation":
        explanations["entries"] = [row for row in explanations.get("entries", []) if _identifier(row) != _identifier(entry)]
        explanations["entries"].append(deepcopy(entry))
    else:
        links["entries"] = [row for row in links.get("entries", []) if _identifier(row) != _identifier(entry)]
        links["entries"].append(deepcopy(entry))
    matches = []
    non_matches = []
    for view in published_views:
        from .presentation import _knowledge_attachments, _is_laboratory_report
        activities = [activity for track in view.get("tracks", []) for activity in track.get("activities", [])]
        by_id = {activity["id"]: activity for activity in activities if activity.get("id")}
        representatives = {report.get("activity_id") for report in (view.get("patient_summary") or {}).get("results", [])
                           if _is_laboratory_report(by_id.get(report.get("activity_id"), {}))}
        attachments = {audience: _knowledge_attachments(activities, explanations, representatives, audience)
                       for audience in sorted(_AUDIENCES)}
        link_entries = {_identifier(row): row for row in links.get("entries", [])}
        link_context = legacy_knowledge_context(view)
        for track in view.get("tracks", []):
            for activity in track.get("activities", []):
                item = {"patient_id": view.get("patient_id"), "patient_name": view.get("patient_name"),
                        "track_id": track.get("id") or activity.get("track_id"), "activity_id": activity.get("id"),
                        "track": track.get("title"), "step": activity.get("patient_display", {}).get("patient_title") or activity.get("title"),
                        "clinical_time": activity.get("clinical_time")}
                audiences = entry.get("audiences", ["patient"]) if kind == "explanation" else ["patient"]
                matched_audiences = []
                for audience in audiences:
                    selected = attachments[audience].get(activity.get("id"), []) if kind == "explanation" else match_legacy_knowledge(activity, link_entries, link_context)
                    if _identifier(entry) in selected:
                        matched_audiences.append(audience)
                if matched_audiences:
                    matches.append({**item, "audiences": matched_audiences, "reason": "Shown for these audiences under the same selection and placement rules used by the patient page."})
                else:
                    non_matches.append({**item, "audiences": audiences, "reason": "Not selected for these audiences and step under the patient page's matching and placement rules."})
    return {"issues": [], "matches": matches, "non_matches": non_matches}


def _patient_preview(published_views: list[dict], entry: dict, sources: list[dict], store: DraftStore) -> dict:
    """Return draft matches and a small before/after comparison to the published item."""
    result = _preview_matches(published_views, entry, sources, store)
    if result.get("issues"):
        return result
    current_item = store.snapshots.item(_identifier(entry))
    current_sources = []
    if current_item:
        _, current_entry, current_sources = current_item
        current_result = _preview_matches(published_views, current_entry, current_sources, store)
    else:
        current_entry, current_result = {}, {"matches": []}

    def match_key(item: dict) -> tuple:
        return (item.get("patient_id"), item.get("track_id"), item.get("activity_id"))

    def audience_placements(items):
        return {(*match_key(item), audience): {**item, "audiences": [audience]}
                for item in items for audience in item.get("audiences", ["patient"])}

    def grouped_placements(items):
        grouped = {}
        for item in items:
            key = match_key(item)
            if key not in grouped:
                grouped[key] = {**item, "audiences": []}
            grouped[key]["audiences"].extend(item["audiences"])
        return list(grouped.values())

    before = audience_placements(current_result.get("matches", []))
    after = audience_placements(result.get("matches", []))
    result["added_matches"] = grouped_placements(after[key] for key in sorted(set(after) - set(before), key=str))
    result["removed_matches"] = grouped_placements(before[key] for key in sorted(set(before) - set(after), key=str))

    def display_value(value):
        if value in (None, "", [], {}):
            return "(none)"
        return json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, (dict, list)) else str(value)

    changes = []
    ignored = {"version", "status", "publicationState"}
    for key in sorted(set(current_entry) | set(entry)):
        if key in ignored:
            continue
        before_value, after_value = current_entry.get(key), entry.get(key)
        if before_value != after_value:
            changes.append({"field": key, "before": display_value(before_value), "after": display_value(after_value)})
    source_ids = set(entry.get("sourceIds", [])) if _kind(entry) == "explanation" else {entry.get("sourceId")}
    draft_sources = [source for source in sources if source.get("sourceId") in source_ids]
    before_sources = deepcopy(current_sources)
    after_sources = deepcopy(draft_sources)
    if before_sources != after_sources:
        changes.append({"field": "sources", "before": display_value(before_sources), "after": display_value(after_sources)})
    result["changes"] = changes
    result["before_match_count"] = len(current_result.get("matches", []))
    result["after_match_count"] = len(result.get("matches", []))
    result["before_audience_placement_count"] = len(before)
    result["after_audience_placement_count"] = len(after)
    return result


def _concept_options(store: DraftStore) -> list[dict]:
    """Expose maintained concepts as ordinary choices for the editor."""
    explanations, links = store.current_catalogs()
    aliases: dict[str, list[str]] = {}
    for catalog in (explanations, links):
        for key, values in (catalog.get("conceptAliases") or {}).items():
            aliases.setdefault(str(key), [])
            if isinstance(values, list):
                aliases[str(key)].extend(str(value) for value in values if value)
        for item in catalog.get("entries", []):
            keys = item.get("conceptKeys") if isinstance(item.get("conceptKeys"), list) else []
            for key in keys:
                aliases.setdefault(str(key), [])
    return sorted(({"key": key, "label": key.replace("_", " ").strip().capitalize() or key,
                    "aliases": list(dict.fromkeys(values))}
                   for key, values in aliases.items()), key=lambda item: (item["label"].casefold(), item["key"]))


def create_knowledge_admin_router(draft_store: DraftStore, pathway_store):
    router = APIRouter()

    def write_draft(action):
        try:
            return action()
        except SaveOperationConflict:
            raise HTTPException(409, {"code": "save_operation_conflict",
                "message": "This save operation ID was already used for a different request. Your edits have not been saved."}) from None
        except RevisionConflict as exc:
            detail = {"code": "draft_revision_conflict",
                      "message": "This knowledge item changed in another window. Compare the latest version before saving.",
                      "current_revision": exc.current_revision}
            if exc.draft_missing:
                detail.update(draft_missing=True, current_published_revision=None,
                              message="This unpublished draft was removed. Compare the latest state before explicitly recreating it.")
            raise HTTPException(409, detail) from None
        except PublishedRevisionConflict as exc:
            raise HTTPException(409, {"code": "published_revision_conflict",
                "message": "The published article changed in another window. Compare the latest published content before saving.",
                "current_published_revision": exc.current_revision, "snapshot_id": exc.snapshot_id}) from None
        except KeyError:
            raise HTTPException(404, "Knowledge item not found.") from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None

    @router.get("/entries")
    def entries(query: str = "", audience: str = "", kind: str = ""):
        return {"entries": draft_store.list(query=query, audience=audience, kind=kind)}

    @router.get("/entries/{knowledge_id}")
    def get_entry(knowledge_id: str):
        value, missing = draft_store.read_detail(knowledge_id)
        if value is None:
            raise HTTPException(404, missing or "Knowledge item not found.")
        return value

    @router.get("/sources")
    def sources():
        snapshot = draft_store.snapshots.current()
        merged, _ = _merge_sources(snapshot["explanations"].get("sources", []), snapshot["links"].get("sources", []))
        return {"sources": merged, "snapshot_id": snapshot["snapshot_id"]}

    @router.get("/concepts")
    def concepts():
        return {"concepts": _concept_options(draft_store)}

    @router.get("/entries/{knowledge_id}/history")
    def history(knowledge_id: str):
        if not draft_store.get(knowledge_id):
            raise HTTPException(404, "Knowledge item not found.")
        raw_rows = draft_store.snapshots.history(knowledge_id)
        rows = []
        for row in raw_rows:
            if rows and row.get("item_revision") == rows[-1].get("item_revision"):
                # 全库中其它条目发布不会成为本条目的新版本；保留实际变化日期。
                rows[-1]["published_at"] = row["published_at"]
                rows[-1]["note"] = row["note"]
            else:
                rows.append(deepcopy(row))
        return {"history": [{**row, "published_revision": row.get("item_revision"),
                             "sources": (draft_store.snapshots.item(knowledge_id, draft_store.snapshots.by_id(row["snapshot_id"])) or (None, None, []))[2],
                             "version": (row.get("entry") or {}).get("version"),
                             "status": _publication_status(row.get("entry") or {})}
                            | {"is_current": index == 0}
                            for index, row in enumerate(rows)]}

    @router.post("/entries")
    def create_entry(body: DraftCreate):
        if body.kind not in {"explanation", "link"}:
            raise HTTPException(422, "Choose an explanation or an external information link.")
        return write_draft(lambda: draft_store.create_draft(body.kind, body.entry, body.sources, body.operation_id))

    @router.put("/entries/{knowledge_id}")
    def update_entry(knowledge_id: str, body: DraftSave):
        if not body.entry:
            raise HTTPException(422, "Knowledge item cannot be empty.")
        return write_draft(lambda: draft_store.save_detail(knowledge_id, body.entry,
            body.sources if "sources" in body.model_fields_set else None, body.base_revision,
            body.base_published_revision, body.operation_id))

    @router.post("/entries/{knowledge_id}/resolve-conflict")
    def resolve_entry_conflict(knowledge_id: str, body: DraftResolve):
        if not body.entry:
            raise HTTPException(422, "Knowledge item cannot be empty.")
        return write_draft(lambda: draft_store.resolve_conflict(knowledge_id, body.entry, body.sources,
            body.expected_draft_revision, body.expected_published_revision, body.operation_id))

    @router.delete("/entries/{knowledge_id}/draft")
    def discard_draft(knowledge_id: str, body: DiscardRequest):
        if not draft_store.get(knowledge_id):
            raise HTTPException(404, "Knowledge item not found.")
        try:
            draft_store.discard(knowledge_id, body.base_revision)
        except RevisionConflict as exc:
            raise HTTPException(409, {"message": "The draft changed in another window. Reload before discarding it.", "current_revision": exc.current_revision}) from None
        return {"discarded": True, "entry": draft_store.detail(knowledge_id)}

    @router.post("/entries/{knowledge_id}/publish")
    def publish_entry(knowledge_id: str, body: PublishRequest):
        try:
            result = draft_store.publish(knowledge_id, body.base_revision, body.base_published_revision, body.note)
        except KeyError:
            raise HTTPException(404, "Knowledge draft not found.") from None
        except RevisionConflict as exc:
            raise HTTPException(409, {"message": "This draft changed in another window. Reload before publishing.", "current_revision": exc.current_revision}) from None
        except PublishedRevisionConflict as exc:
            raise HTTPException(409, {"message": "This knowledge item was published from another window. Reload before publishing.",
                                      "current_published_revision": exc.current_revision, "snapshot_id": exc.snapshot_id}) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None
        return {**result, "published_revision": result["snapshot_id"]}

    @router.post("/entries/{knowledge_id}/restore")
    def restore_entry(knowledge_id: str, body: RestoreRequest):
        try:
            result = draft_store.restore(knowledge_id, body.snapshot_id, body.base_published_revision, body.note)
        except KeyError:
            raise HTTPException(404, "The requested published version was not found.") from None
        except PublishedRevisionConflict as exc:
            raise HTTPException(409, {"message": "This knowledge item changed in another window. Reload before restoring.",
                                      "current_published_revision": exc.current_revision, "snapshot_id": exc.snapshot_id}) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return {**result, "published_revision": result["snapshot_id"]}

    @router.post("/entries/{knowledge_id}/retire")
    def retire_entry(knowledge_id: str, body: RetireRequest):
        try:
            result = draft_store.retire(knowledge_id, body.base_published_revision, body.note)
        except KeyError:
            raise HTTPException(404, "Knowledge item not found.") from None
        except PublishedRevisionConflict as exc:
            raise HTTPException(409, {"message": "This knowledge item changed in another window. Reload before retiring.",
                                      "current_published_revision": exc.current_revision, "snapshot_id": exc.snapshot_id}) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return {**result, "published_revision": result["snapshot_id"]}

    @router.post("/preview")
    def preview(body: PreviewRequest):
        if body.kind not in {"explanation", "link"}:
            raise HTTPException(422, "Choose an explanation or an external information link.")
        entry = body.entry
        if body.kind == "explanation" and not entry.get("explanationId"):
            entry = _entry_with_id(entry, body.kind)
        elif body.kind == "link" and not entry.get("knowledgeId"):
            entry = _entry_with_id(entry, body.kind)
        snapshot = draft_store.snapshots.current()
        published_sources = [*snapshot["explanations"].get("sources", []),
                             *snapshot["links"].get("sources", [])]
        merged, conflicts = _merge_sources(published_sources, body.sources)
        views = []
        for patient in pathway_store.list_patients():
            if not patient.get("has_published_view"):
                continue
            view = pathway_store.published_view(patient["patient_id"])
            if view:
                views.append(view)
        result = _patient_preview(views, _publication_candidate(entry), merged, draft_store)
        if conflicts:
            result["issues"] = list(dict.fromkeys([*result.get("issues", []), *conflicts]))
            result["matches"] = []
        return result

    return router
