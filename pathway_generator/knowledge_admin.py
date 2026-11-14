"""Isolated draft editing and read-only previews for the maintained knowledge."""
from __future__ import annotations

from copy import deepcopy
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .config import ROOT
from .knowledge_matching import _matches, activity_concepts
from .patient_explanations import _validated_catalog, load_patient_explanations
from .knowledge_publication import (KnowledgeSnapshotStore, PublishedRevisionConflict,
                                    load_published_knowledge_snapshot)


EXPLANATIONS_PATH = ROOT / "data" / "knowledge" / "patient-explanations-v1.json"
LINK_CATALOG_PATH = ROOT / "data" / "knowledge" / "catalog-v0.2.json"
_AUDIENCES = {"patient", "caregiver", "professional"}


def default_database_path() -> Path:
    configured = os.environ.get("PATHWAY_KNOWLEDGE_ADMIN_DATABASE")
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
        try:
            candidate = {
                "catalogId": "patient-explanations", "version": "draft", "language": "en",
                "reviewedAt": "draft", "policy": {},
                "sources": [source for source in sources if isinstance(source, dict) and source.get("sourceId") in raw_refs],
                "entries": [{**entry, "explanationId": identifier or "draft"}],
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
                "base_published_revision": row[7] if len(row) > 7 else None}

    def get(self, identifier: str) -> dict | None:
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT knowledge_id,kind,revision,entry_json,sources_json,base_entry_json,updated_at,base_published_revision FROM knowledge_drafts WHERE knowledge_id=?", (identifier,)).fetchone()
        if row:
            return self._decode(row)
        base = self._base(identifier)
        if not base:
            return None
        kind, entry, sources = base
        return {"id": identifier, "kind": kind, "revision": 0, "entry": entry,
                "sources": sources, "base": deepcopy(entry), "updated_at": None,
                "base_published_revision": self.snapshots.item_revision(identifier)}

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

    def save(self, identifier: str, kind: str, entry: dict, sources: list[dict] | None, base_revision: int | None) -> dict:
        entry = _entry_with_id(entry, kind)
        if _identifier(entry) != identifier:
            raise ValueError("The item ID cannot be changed while editing.")
        supplied_sources = sources is not None
        sources = sources or []
        source_ids = set()
        for source in sources:
            if not isinstance(source, dict) or not isinstance(source.get("sourceId"), str) or not source["sourceId"].strip():
                raise ValueError("Each source needs a source ID.")
            if source["sourceId"] in source_ids:
                raise ValueError("Source IDs must be unique within this item.")
            source_ids.add(source["sourceId"])
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT knowledge_id,kind,revision,entry_json,sources_json,base_entry_json,updated_at,base_published_revision FROM knowledge_drafts WHERE knowledge_id=?", (identifier,)).fetchone()
            if row:
                current = self._decode(row)
                if base_revision != current["revision"]:
                    raise RevisionConflict(current["revision"])
                if current["kind"] != kind:
                    raise ValueError("The item type cannot be changed while editing.")
                base_entry = current["base"]
                previous_sources = current["sources"]
                revision = current["revision"] + 1
            else:
                base = self._base(identifier)
                if base:
                    base_kind, base_entry, previous_sources = base
                    if base_kind != kind:
                        raise ValueError("The item type does not match its existing published ID.")
                else:
                    if base_revision not in (None, 0):
                        raise RevisionConflict(0)
                    base_entry = None
                    previous_sources = []
                revision = 1
            source_map = ({item["sourceId"]: deepcopy(item) for item in previous_sources
                           if isinstance(item, dict) and isinstance(item.get("sourceId"), str)}
                          if not supplied_sources else {})
            for source in sources:
                if isinstance(source, dict) and isinstance(source.get("sourceId"), str):
                    source_id = source["sourceId"]
                    source_map[source_id] = {**source_map.get(source_id, {}), **deepcopy(source)}
            saved_sources = list(source_map.values())
            base_published_revision = current.get("base_published_revision") if row else self.snapshots.item_revision(identifier)
            if base_published_revision is None:
                base_published_revision = self.snapshots.item_revision(identifier)
            db.execute("""INSERT INTO knowledge_drafts(knowledge_id,kind,revision,entry_json,sources_json,base_entry_json,updated_at,base_published_revision)
                VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP,?)
                ON CONFLICT(knowledge_id) DO UPDATE SET kind=excluded.kind,revision=excluded.revision,
                entry_json=excluded.entry_json,sources_json=excluded.sources_json,base_entry_json=excluded.base_entry_json,updated_at=CURRENT_TIMESTAMP""",
                (identifier, kind, revision, json.dumps(entry, ensure_ascii=False, sort_keys=True),
                 json.dumps(saved_sources, ensure_ascii=False, sort_keys=True),
                 json.dumps(base_entry, ensure_ascii=False, sort_keys=True) if base_entry is not None else None,
                 base_published_revision))
            db.commit()
        return self.get(identifier)

    def all_matching_catalogs(self) -> tuple[dict, dict]:
        current = self.snapshots.current()
        explanations = deepcopy(current["explanations"])
        links = deepcopy(current["links"])
        with closing(self._connect()) as db, db:
            rows = db.execute("SELECT knowledge_id,kind,entry_json,sources_json FROM knowledge_drafts").fetchall()
        for identifier, kind, entry_json, sources_json in rows:
            entry, sources = json.loads(entry_json), json.loads(sources_json)
            target = explanations if kind == "explanation" else links
            source_ids = set(entry.get("sourceIds", [])) if kind == "explanation" else {entry.get("sourceId")}
            base_sources = {row.get("sourceId"): row for row in target.get("sources", [])}
            for source in sources:
                source_id = source.get("sourceId")
                if source_id:
                    target["sources"] = [row for row in target.get("sources", []) if row.get("sourceId") != source_id]
                    target.setdefault("sources", []).append(deepcopy(source))
            target["entries"] = [row for row in target.get("entries", []) if _identifier(row) != identifier]
            # Drafts are included only in admin preview, never in patient-facing loads.
            entry["status"] = "active"
            target.setdefault("entries", []).append(entry)
        return explanations, links

    def detail(self, identifier: str) -> dict | None:
        draft = self.get(identifier)
        if not draft:
            return None
        current_snapshot = self.snapshots.current()
        published = self.snapshots.item(identifier, current_snapshot)
        published_entry = published[1] if published else None
        return {"revision": draft["revision"], "entry": draft["entry"], "sources": draft["sources"],
                "kind": draft["kind"], "base": draft["base"], "updated_at": draft["updated_at"],
                "base_published_revision": draft["base_published_revision"],
                "published_revision": self.snapshots.item_revision(identifier, current_snapshot),
                "published_snapshot_id": current_snapshot["snapshot_id"],
                "published_version": published_entry.get("version") if published_entry else None,
                "status": (published_entry or draft["entry"]).get("status") or (published_entry or draft["entry"]).get("publicationState") or "draft"}

    def publish(self, identifier: str, base_revision: int, base_published_revision: str | None, note: str = "") -> dict:
        draft = self.get(identifier)
        if not draft:
            raise KeyError(identifier)
        if draft["revision"] != base_revision:
            raise RevisionConflict(draft["revision"])
        expected_base = base_published_revision if base_published_revision is not None else draft["base_published_revision"]
        if expected_base != draft["base_published_revision"]:
            raise PublishedRevisionConflict(self.snapshots.item_revision(identifier), self.snapshots.current()["snapshot_id"])
        entry = deepcopy(draft["entry"])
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
            db.execute("DELETE FROM knowledge_drafts WHERE knowledge_id=?", (identifier,))
        return result

    def restore(self, identifier: str, snapshot_id: str, base_published_revision: str | None, note: str = "Restored an earlier published version") -> dict:
        return self.snapshots.restore(identifier, snapshot_id, base_published_revision, note)

    def retire(self, identifier: str, base_published_revision: str | None, note: str = "Knowledge item retired") -> dict:
        return self.snapshots.retire(identifier, base_published_revision, note)


class RevisionConflict(Exception):
    def __init__(self, current_revision: int):
        self.current_revision = current_revision


class DraftSave(BaseModel):
    model_config = ConfigDict(extra="allow")
    base_revision: int | None = None
    entry: dict[str, Any]
    sources: list[dict[str, Any]] | None = None


class DraftCreate(BaseModel):
    model_config = ConfigDict(extra="allow")
    entry: dict[str, Any]
    sources: list[dict[str, Any]] = Field(default_factory=list)
    kind: str = "explanation"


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


def _preview_matches(published_views: list[dict], entry: dict, sources: list[dict], store: DraftStore) -> dict:
    errors = _draft_issues(entry, sources, [], store)
    if errors:
        return {"issues": errors, "matches": [], "non_matches": []}
    explanations, links = store.all_matching_catalogs()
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
        context = set()
        for candidate_track in view.get("tracks", []):
            for candidate in candidate_track.get("activities", []):
                facts = [fact for fact in candidate.get("facts", [])
                         if fact.get("fact_type") in {"diagnosis", "context"}
                         and not fact.get("is_negated") and not fact.get("is_historical")
                         and fact.get("status") in {"confirmed", "active", "reported"}]
                context.update(activity_concepts({"facts": facts}, explanations))
        for track in view.get("tracks", []):
            for activity in track.get("activities", []):
                decorated = {**activity, "context_concept_keys": sorted(context)}
                matching_catalog = explanations if kind == "explanation" else links
                match_context = {"current_flu": bool({"influenza", "flu"} & context),
                                 "known_diabetes": bool({"type1_diabetes", "type2_diabetes", "diabetes"} & context)}
                matched = _matches(decorated, entry, matching_catalog, match_context)
                if kind == "explanation":
                    audiences = entry.get("audiences", ["patient"])
                    blocks = entry.get("contentBlocks")
                    has_patient_block = not isinstance(blocks, list) or any(
                        "patient" in block.get("audiences", audiences) for block in blocks if isinstance(block, dict))
                    matched = matched and "patient" in audiences and has_patient_block
                item = {"patient_id": view.get("patient_id"), "patient_name": view.get("patient_name"),
                        "track": track.get("title"), "step": activity.get("patient_display", {}).get("patient_title") or activity.get("title"),
                        "clinical_time": activity.get("clinical_time")}
                if matched:
                    matches.append({**item, "reason": "记录中的事项符合这条知识设置的概念、步骤类型和状态条件。"})
                else:
                    non_matches.append({**item, "reason": "记录中的事项不符合这条知识设置的概念、步骤类型或状态条件。"})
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
        return (item.get("patient_id"), item.get("track"), item.get("step"), item.get("clinical_time"))

    before = {match_key(item): item for item in current_result.get("matches", [])}
    after = {match_key(item): item for item in result.get("matches", [])}
    result["added_matches"] = [after[key] for key in sorted(set(after) - set(before), key=str)]
    result["removed_matches"] = [before[key] for key in sorted(set(before) - set(after), key=str)]

    def display_value(value):
        if value in (None, "", [], {}):
            return "（无）"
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
    before_sources = [{key: source.get(key) for key in ("sourceId", "title", "publisher", "url", "language", "evidenceExcerpt")
                       if source.get(key) not in (None, "")} for source in current_sources]
    after_sources = [{key: source.get(key) for key in ("sourceId", "title", "publisher", "url", "language", "evidenceExcerpt")
                      if source.get(key) not in (None, "")} for source in draft_sources]
    if before_sources != after_sources:
        changes.append({"field": "sources", "before": display_value(before_sources), "after": display_value(after_sources)})
    result["changes"] = changes
    result["before_match_count"] = len(before)
    result["after_match_count"] = len(after)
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

    @router.get("/entries")
    def entries(query: str = "", audience: str = "", kind: str = ""):
        return {"entries": draft_store.list(query=query, audience=audience, kind=kind)}

    @router.get("/entries/{knowledge_id}")
    def get_entry(knowledge_id: str):
        value = draft_store.detail(knowledge_id)
        if value is None:
            raise HTTPException(404, "Knowledge item not found.")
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
        rows = draft_store.snapshots.history(knowledge_id)
        current_revision = draft_store.snapshots.item_revision(knowledge_id)
        return {"history": [{**row, "published_revision": row.get("item_revision"),
                             "version": (row.get("entry") or {}).get("version"),
                             "status": ((row.get("entry") or {}).get("status") or (row.get("entry") or {}).get("publicationState"))}
                            | {"is_current": row.get("item_revision") == current_revision}
                            for row in rows]}

    @router.post("/entries")
    def create_entry(body: DraftCreate):
        if body.kind not in {"explanation", "link"}:
            raise HTTPException(422, "Choose an explanation or an external information link.")
        entry = _entry_with_id(body.entry, body.kind)
        identifier = _identifier(entry)
        if draft_store.get(identifier):
            raise HTTPException(409, "This knowledge ID already exists.")
        try:
            saved = draft_store.save(identifier, body.kind, entry, body.sources, None)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None
        return draft_store.detail(identifier)

    @router.put("/entries/{knowledge_id}")
    def update_entry(knowledge_id: str, body: DraftSave):
        if not body.entry:
            raise HTTPException(422, "Knowledge item cannot be empty.")
        current = draft_store.get(knowledge_id)
        kind = current["kind"] if current else _kind(body.entry)
        if kind not in {"explanation", "link"}:
            raise HTTPException(422, "Choose an explanation or an external information link.")
        try:
            draft_store.save(knowledge_id, kind, body.entry, body.sources if "sources" in body.model_fields_set else None, body.base_revision)
        except RevisionConflict as exc:
            raise HTTPException(409, {"message": "This knowledge item changed in another window. Reload it before saving.", "current_revision": exc.current_revision}) from None
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None
        return draft_store.detail(knowledge_id)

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
        result = _patient_preview(views, entry, merged, draft_store)
        if conflicts:
            result["issues"] = list(dict.fromkeys([*result.get("issues", []), *conflicts]))
            result["matches"] = []
        return result

    return router
