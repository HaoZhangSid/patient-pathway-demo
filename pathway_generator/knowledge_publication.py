"""Immutable, atomic publication snapshots for the maintained knowledge."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from .config import configuration_value


ROOT = Path(__file__).resolve().parents[1]
EXPLANATIONS_PATH = ROOT / "data" / "knowledge" / "patient-explanations-v1.json"
LINKS_PATH = ROOT / "data" / "knowledge" / "catalog-v0.2.json"


def default_database_path() -> Path:
    configured = configuration_value("PATHWAY_KNOWLEDGE_ADMIN_DATABASE")
    path = Path(configured) if configured else ROOT / ".runtime" / "knowledge-admin.sqlite3"
    return path if path.is_absolute() else ROOT / path


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _token(item: tuple[dict, list[dict]] | None) -> str:
    return sha256(_json(item or {}).encode("utf-8")).hexdigest()


def _entry_and_sources(explanations: dict, links: dict, identifier: str):
    for entry in explanations.get("entries", []):
        if entry.get("explanationId") == identifier:
            source_ids = set(entry.get("sourceIds", []))
            sources = [row for row in explanations.get("sources", []) if row.get("sourceId") in source_ids]
            return "explanation", deepcopy(entry), deepcopy(sources)
    for entry in links.get("entries", []):
        if entry.get("knowledgeId") == identifier:
            source = next((row for row in links.get("sources", []) if row.get("sourceId") == entry.get("sourceId")), None)
            return "link", deepcopy(entry), [deepcopy(source)] if source else []
    return None


class KnowledgeSnapshotStore:
    def __init__(self, path: str | Path | None = None, *, explanations: dict | None = None,
                 links: dict | None = None):
        self.path = str(path if path is not None else default_database_path())
        self._memory_uri = self.path == ":memory:" or self.path.startswith("file:")
        self._keeper = None
        if self.path == ":memory:":
            self.path = f"file:knowledge-snapshots-{uuid4().hex}?mode=memory&cache=shared"
            self._keeper = sqlite3.connect(self.path, uri=True, check_same_thread=False)
        self._baseline = deepcopy(explanations) if explanations is not None else None
        self._baseline_links = deepcopy(links) if links is not None else None
        if self.path != ":memory:" and not self.path.startswith("file:"):
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                parent_snapshot_id TEXT,
                published_at TEXT NOT NULL,
                note TEXT NOT NULL,
                explanations_json TEXT NOT NULL,
                links_json TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_snapshot_current (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), snapshot_id TEXT NOT NULL
            )""")
            current = db.execute("SELECT snapshot_id FROM knowledge_snapshot_current WHERE singleton=1").fetchone()
            if not current:
                self._baseline = self._baseline if self._baseline is not None else json.loads(EXPLANATIONS_PATH.read_text(encoding="utf-8"))
                self._baseline_links = self._baseline_links if self._baseline_links is not None else json.loads(LINKS_PATH.read_text(encoding="utf-8"))
                digest = sha256((_json(self._baseline) + "\0" + _json(self._baseline_links)).encode("utf-8")).hexdigest()
                snapshot_id = "baseline-" + digest[:24]
                db.execute("""INSERT OR IGNORE INTO knowledge_snapshots
                    (snapshot_id,parent_snapshot_id,published_at,note,explanations_json,links_json)
                    VALUES(?,NULL,?,?,?,?)""",
                    (snapshot_id, datetime.now(timezone.utc).isoformat(), "Initial maintained catalog", _json(self._baseline), _json(self._baseline_links)))
                db.execute("INSERT OR REPLACE INTO knowledge_snapshot_current(singleton,snapshot_id) VALUES(1,?)", (snapshot_id,))

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10, uri=self._memory_uri)

    @staticmethod
    def _decode(row) -> dict:
        return {"snapshot_id": row[0], "parent_snapshot_id": row[1], "published_at": row[2], "note": row[3],
                "explanations": json.loads(row[4]), "links": json.loads(row[5])}

    def current(self) -> dict:
        with closing(self._connect()) as db:
            row = db.execute("""SELECT s.snapshot_id,s.parent_snapshot_id,s.published_at,s.note,s.explanations_json,s.links_json
                FROM knowledge_snapshots s JOIN knowledge_snapshot_current c ON c.snapshot_id=s.snapshot_id
                WHERE c.singleton=1""").fetchone()
        if not row:
            raise RuntimeError("Knowledge snapshot initialization failed.")
        return self._decode(row)

    def by_id(self, snapshot_id: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("""SELECT snapshot_id,parent_snapshot_id,published_at,note,explanations_json,links_json
                FROM knowledge_snapshots WHERE snapshot_id=?""", (snapshot_id,)).fetchone()
        return self._decode(row) if row else None

    def history(self, identifier: str | None = None) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT s.snapshot_id,s.parent_snapshot_id,s.published_at,s.note,s.explanations_json,s.links_json
                FROM knowledge_snapshots s ORDER BY s.rowid DESC""").fetchall()
        result = []
        for row in rows:
            snapshot = self._decode(row)
            item = _entry_and_sources(snapshot["explanations"], snapshot["links"], identifier) if identifier else None
            if identifier and item is None:
                continue
            result.append({"snapshot_id": snapshot["snapshot_id"], "parent_snapshot_id": snapshot["parent_snapshot_id"],
                           "published_at": snapshot["published_at"], "note": snapshot["note"],
                           "item_revision": _token(item) if identifier else None,
                           "entry": item[1] if item else None})
        return result

    def item(self, identifier: str, snapshot: dict | None = None):
        snapshot = snapshot or self.current()
        return _entry_and_sources(snapshot["explanations"], snapshot["links"], identifier)

    def item_revision(self, identifier: str, snapshot: dict | None = None) -> str:
        return _token(self.item(identifier, snapshot))

    def item_updated_at(self, identifier: str) -> str | None:
        """Return when this item last changed, ignoring unrelated catalog publishes."""
        history = self.history(identifier)
        if not history:
            return None
        current_revision = history[0]["item_revision"]
        for index, row in enumerate(history):
            if row["item_revision"] != current_revision:
                break
            if index + 1 < len(history) and history[index + 1]["item_revision"] != current_revision:
                return row["published_at"]
        return history[-1]["published_at"]

    def publish(self, identifier: str, kind: str, entry: dict, sources: list[dict],
                base_published_revision: str | None, note: str = "") -> dict:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT s.snapshot_id,s.parent_snapshot_id,s.published_at,s.note,s.explanations_json,s.links_json
                FROM knowledge_snapshots s JOIN knowledge_snapshot_current c ON c.snapshot_id=s.snapshot_id
                WHERE c.singleton=1""").fetchone()
            current = self._decode(row)
            existing = self.item(identifier, current)
            expected = base_published_revision if base_published_revision is not None else _token(None)
            if _token(existing) != expected:
                db.rollback()
                raise PublishedRevisionConflict(_token(existing), current["snapshot_id"])
            explanations, links = current["explanations"], current["links"]
            target = explanations if kind == "explanation" else links
            id_field = "explanationId" if kind == "explanation" else "knowledgeId"
            if kind not in {"explanation", "link"}:
                db.rollback()
                raise ValueError("Choose an explanation or an external information link.")
            target["entries"] = [item for item in target.get("entries", []) if item.get(id_field) != identifier]
            if kind == "explanation":
                source_ids = set(entry.get("sourceIds", []))
            else:
                source_ids = {entry.get("sourceId")}
            for source in sources:
                source_id = source.get("sourceId")
                if source_id in source_ids:
                    for catalog in (explanations, links):
                        existing_source_ids = {item.get("sourceId") for item in catalog.get("sources", [])}
                        if source_id in existing_source_ids:
                            catalog["sources"] = [item for item in catalog.get("sources", []) if item.get("sourceId") != source_id]
                            catalog.setdefault("sources", []).append(deepcopy(source))
                    # 新来源在任何目录中都不存在时，也必须与引用它的条目一起发布。
                    if source_id not in {item.get("sourceId") for item in target.get("sources", [])}:
                        target.setdefault("sources", []).append(deepcopy(source))
            target.setdefault("entries", []).append(deepcopy(entry))
            for catalog in (explanations, links):
                referenced = set()
                for catalog_entry in catalog.get("entries", []):
                    if catalog.get("catalogId") == "patient-explanations":
                        referenced.update(catalog_entry.get("sourceIds", []))
                    elif catalog_entry.get("sourceId"):
                        referenced.add(catalog_entry["sourceId"])
                catalog["sources"] = [item for item in catalog.get("sources", [])
                                      if item.get("sourceId") in referenced]
            snapshot_id = "snapshot-" + uuid4().hex
            published_at = datetime.now(timezone.utc).isoformat()
            db.execute("""INSERT INTO knowledge_snapshots
                (snapshot_id,parent_snapshot_id,published_at,note,explanations_json,links_json)
                VALUES(?,?,?,?,?,?)""",
                (snapshot_id, current["snapshot_id"], published_at, note, _json(explanations), _json(links)))
            db.execute("INSERT OR REPLACE INTO knowledge_snapshot_current(singleton,snapshot_id) VALUES(1,?)", (snapshot_id,))
            db.commit()
        return {"snapshot_id": snapshot_id, "parent_snapshot_id": current["snapshot_id"], "published_at": published_at, "note": note}

    def restore(self, identifier: str, source_snapshot_id: str, base_published_revision: str | None,
                note: str = "Restored an earlier published version") -> dict:
        with closing(self._connect()) as db:
            source_row = db.execute("""SELECT snapshot_id,parent_snapshot_id,published_at,note,explanations_json,links_json
                FROM knowledge_snapshots WHERE snapshot_id=?""", (source_snapshot_id,)).fetchone()
            if not source_row:
                raise KeyError(source_snapshot_id)
            source_snapshot = self._decode(source_row)
        item = self.item(identifier, source_snapshot)
        if item is None:
            raise KeyError(identifier)
        kind, entry, sources = item
        return self.publish(identifier, kind, entry, sources, base_published_revision, note)

    def retire(self, identifier: str, base_published_revision: str | None, note: str = "Knowledge item retired") -> dict:
        current = self.current()
        item = self.item(identifier, current)
        if not item:
            raise KeyError(identifier)
        kind, entry, sources = item
        if kind == "explanation":
            entry["status"] = "retired"
        else:
            entry["publicationState"] = "retired"
        return self.publish(identifier, kind, entry, sources, base_published_revision, note)


class PublishedRevisionConflict(Exception):
    def __init__(self, current_revision: str, snapshot_id: str):
        self.current_revision = current_revision
        self.snapshot_id = snapshot_id


def _default_store() -> KnowledgeSnapshotStore:
    return KnowledgeSnapshotStore()


def load_published_knowledge_snapshot(store: KnowledgeSnapshotStore | None = None) -> dict:
    return (store or _default_store()).current()


def load_published_knowledge_catalogs() -> tuple[dict, dict]:
    snapshot = load_published_knowledge_snapshot()
    return deepcopy(snapshot["explanations"]), deepcopy(snapshot["links"])
