"""SQLite storage. One Database object per thread."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .errors import AppError
from .models import Activity, Collection, Draft, GitInfo, Project, Publication, SyncRule, SyncRun
from .storage import Usage

ACTIVITY_LIMIT = 1000

# Append new migrations; never edit one that has shipped.
MIGRATIONS = (
    """
    CREATE TABLE projects (
        key           TEXT PRIMARY KEY,
        path          TEXT NOT NULL,
        name          TEXT NOT NULL,
        kind          TEXT NOT NULL,
        language      TEXT NOT NULL DEFAULT '',
        framework     TEXT NOT NULL DEFAULT '',
        markers       TEXT NOT NULL DEFAULT '[]',
        technologies  TEXT NOT NULL DEFAULT '[]',
        last_modified REAL,
        size_bytes    INTEGER NOT NULL DEFAULT 0,
        file_count    INTEGER NOT NULL DEFAULT 0,
        parent_key    TEXT NOT NULL DEFAULT '',
        git           TEXT NOT NULL DEFAULT '{}',
        source        TEXT NOT NULL DEFAULT 'scan',
        missing       INTEGER NOT NULL DEFAULT 0,
        ignored       INTEGER NOT NULL DEFAULT 0,
        first_seen    REAL NOT NULL,
        last_scanned  REAL NOT NULL
    );
    CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE activity (
        id        INTEGER PRIMARY KEY,
        timestamp REAL NOT NULL,
        level     TEXT NOT NULL,
        message   TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE publications (
        id          INTEGER PRIMARY KEY,
        project_key TEXT NOT NULL,
        project     TEXT NOT NULL,
        timestamp   REAL NOT NULL,
        repository  TEXT NOT NULL,
        private     INTEGER NOT NULL,
        branch      TEXT NOT NULL DEFAULT '',
        commit_sha  TEXT NOT NULL DEFAULT '',
        files       INTEGER NOT NULL DEFAULT 0,
        succeeded   INTEGER NOT NULL,
        message     TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX publications_by_project ON publications (project_key, id);
    """,
    """
    ALTER TABLE projects ADD COLUMN sync_error TEXT NOT NULL DEFAULT '';
    CREATE TABLE sync_rules (
        project_key      TEXT PRIMARY KEY,
        mode             TEXT NOT NULL,
        interval_minutes INTEGER NOT NULL,
        repository       TEXT NOT NULL,
        private          INTEGER NOT NULL,
        branch           TEXT NOT NULL,
        last_run         REAL NOT NULL DEFAULT 0,
        failing          INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE sync_runs (
        id          INTEGER PRIMARY KEY,
        project_key TEXT NOT NULL,
        project     TEXT NOT NULL,
        repository  TEXT NOT NULL,
        trigger     TEXT NOT NULL,
        outcome     TEXT NOT NULL,
        message     TEXT NOT NULL,
        pulled      INTEGER NOT NULL,
        pushed      INTEGER NOT NULL,
        timestamp   REAL NOT NULL
    );
    CREATE INDEX sync_runs_by_project ON sync_runs (project_key, id);
    """,
    """
    CREATE TABLE ai_drafts (
        id          INTEGER PRIMARY KEY,
        project_key TEXT NOT NULL,
        project     TEXT NOT NULL,
        task        TEXT NOT NULL,
        model       TEXT NOT NULL,
        text        TEXT NOT NULL,
        outcome     TEXT NOT NULL DEFAULT '',
        timestamp   REAL NOT NULL
    );
    """,
    """
    ALTER TABLE projects ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE projects ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE collections (
        id   INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE
    );
    CREATE TABLE collection_projects (
        collection_id INTEGER NOT NULL,
        project_key   TEXT NOT NULL,
        PRIMARY KEY (collection_id, project_key)
    );
    CREATE TABLE storage_usage (
        project_key TEXT PRIMARY KEY,
        source      INTEGER NOT NULL,
        git         INTEGER NOT NULL,
        generated   INTEGER NOT NULL,
        folders     TEXT NOT NULL,
        unreadable  INTEGER NOT NULL,
        measured    REAL NOT NULL
    );
    """,
)


class DatabaseError(AppError):
    """The inventory cannot be used. The message is suitable for display."""


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._db = None
        try:
            self._db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA journal_mode=WAL")
            self._migrate()
        except sqlite3.Error as error:
            self.close()
            raise DatabaseError(f"The inventory at {self.path} cannot be opened: {error}") from error
        except DatabaseError:
            self.close()
            raise

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @contextmanager
    def transaction(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def _migrate(self) -> None:
        if self._version() == len(MIGRATIONS):
            return
        with self.transaction():
            version = self._version()  # Another instance may have migrated meanwhile
            if version > len(MIGRATIONS):
                raise DatabaseError("This inventory was created by a newer version of RepoBridge.")
            for script in MIGRATIONS[version:]:
                for statement in script.split(";"):
                    if statement.strip():
                        self._db.execute(statement)
            self._db.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")

    def _version(self) -> int:
        return self._db.execute("PRAGMA user_version").fetchone()[0]

    # --- Projects -------------------------------------------------------------------------

    def projects(self, ignored: bool = False) -> list[Project]:
        rows = self._db.execute(
            "SELECT * FROM projects WHERE ignored = ? ORDER BY name COLLATE NOCASE", (int(ignored),))
        return [self._project(row) for row in rows]

    def project(self, key: str) -> Project | None:
        row = self._db.execute("SELECT * FROM projects WHERE key = ?", (key,)).fetchone()
        return self._project(row) if row else None

    @staticmethod
    def _project(row: sqlite3.Row) -> Project:
        values = dict(row)
        values["markers"] = json.loads(values["markers"])
        values["technologies"] = json.loads(values["technologies"])
        values["git"] = GitInfo(**json.loads(values["git"]))
        for flag in ("missing", "ignored", "favorite", "archived"):
            values[flag] = bool(values[flag])
        return Project(**values)

    def upsert(self, project: Project) -> bool:
        """Save facts about a project; return True if it is new.

        First-seen date, manual registration and the hidden flag survive later scans.
        """
        known = self._db.execute("SELECT 1 FROM projects WHERE key = ?", (project.key,)).fetchone()
        self._db.execute(
            """
            INSERT INTO projects (key, path, name, kind, language, framework, markers,
                technologies, last_modified, size_bytes, file_count, parent_key, git, source,
                missing, ignored, first_seen, last_scanned)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                path = excluded.path, name = excluded.name, kind = excluded.kind,
                language = excluded.language, framework = excluded.framework,
                markers = excluded.markers, technologies = excluded.technologies,
                last_modified = excluded.last_modified, size_bytes = excluded.size_bytes,
                file_count = excluded.file_count, parent_key = excluded.parent_key,
                git = excluded.git, missing = 0, last_scanned = excluded.last_scanned,
                source = CASE WHEN excluded.source = 'manual' THEN 'manual' ELSE source END
            """,
            (project.key, project.path, project.name, project.kind, project.language,
             project.framework, json.dumps(project.markers), json.dumps(project.technologies),
             project.last_modified, project.size_bytes, project.file_count, project.parent_key,
             json.dumps(asdict(project.git)), project.source, time.time(), project.last_scanned))
        return known is None

    def set_git(self, key: str, git: GitInfo) -> None:
        self._db.execute("UPDATE projects SET git = ? WHERE key = ?", (json.dumps(asdict(git)), key))

    def set_missing(self, key: str, missing: bool = True) -> None:
        self._db.execute("UPDATE projects SET missing = ? WHERE key = ?", (int(missing), key))

    def set_ignored(self, key: str, ignored: bool) -> None:
        self._db.execute("UPDATE projects SET ignored = ? WHERE key = ?", (int(ignored), key))

    def delete(self, key: str) -> None:
        self._db.execute("DELETE FROM projects WHERE key = ?", (key,))
        for table in ("sync_rules", "collection_projects", "storage_usage"):
            self._db.execute(f"DELETE FROM {table} WHERE project_key = ?", (key,))

    def set_favorite(self, key: str, favorite: bool) -> None:
        self._db.execute("UPDATE projects SET favorite = ? WHERE key = ?", (int(favorite), key))

    def set_archived(self, key: str, archived: bool) -> None:
        self._db.execute("UPDATE projects SET archived = ? WHERE key = ?", (int(archived), key))

    # --- Collections ----------------------------------------------------------------------

    def collections(self) -> list[Collection]:
        found = {row["id"]: Collection(row["id"], row["name"])
                 for row in self._db.execute("SELECT * FROM collections ORDER BY name COLLATE NOCASE")}
        for row in self._db.execute("SELECT * FROM collection_projects"):
            if row["collection_id"] in found:
                found[row["collection_id"]].keys.add(row["project_key"])
        return list(found.values())

    def save_collection(self, name: str, collection_id: int | None = None) -> int:
        """Create or rename."""
        name = " ".join(name.split())[:60]
        if not name:
            raise DatabaseError("Enter a name for the collection.")
        try:
            if collection_id is None:
                return self._db.execute("INSERT INTO collections (name) VALUES (?)", (name,)).lastrowid
            self._db.execute("UPDATE collections SET name = ? WHERE id = ?", (name, collection_id))
            return collection_id
        except sqlite3.IntegrityError:
            raise DatabaseError(f"There is already a collection named {name}.") from None

    def delete_collection(self, collection_id: int) -> None:
        with self.transaction():
            self._db.execute("DELETE FROM collection_projects WHERE collection_id = ?", (collection_id,))
            self._db.execute("DELETE FROM collections WHERE id = ?", (collection_id,))

    def set_in_collection(self, collection_id: int, key: str, member: bool) -> None:
        if member:
            self._db.execute("INSERT OR IGNORE INTO collection_projects VALUES (?, ?)", (collection_id, key))
        else:
            self._db.execute("DELETE FROM collection_projects WHERE collection_id = ? AND project_key = ?",
                             (collection_id, key))

    # --- Storage --------------------------------------------------------------------------

    def save_usage(self, key: str, usage: Usage) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO storage_usage VALUES (?, ?, ?, ?, ?, ?, ?)",
            (key, usage.source, usage.git, usage.generated, json.dumps(usage.folders), usage.unreadable,
             usage.measured or time.time()))

    def usage(self) -> dict[str, Usage]:
        return {row["project_key"]: Usage(row["source"], row["git"], row["generated"],
                                          [(name, size) for name, size in json.loads(row["folders"])],
                                          row["unreadable"], row["measured"])
                for row in self._db.execute("SELECT * FROM storage_usage")}

    # --- Publications ---------------------------------------------------------------------

    def add_publication(self, entry: Publication) -> None:
        self._db.execute(
            "INSERT INTO publications (project_key, project, timestamp, repository, private, branch, "
            "commit_sha, files, succeeded, message) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (entry.project_key, entry.project, entry.timestamp or time.time(), entry.repository,
             int(entry.private), entry.branch, entry.commit_sha, entry.files, int(entry.succeeded),
             entry.message))

    def publications(self, project_key: str = "", limit: int = 200) -> list[Publication]:
        """Newest first, for one project or for all."""
        rows = self._db.execute(
            "SELECT project_key, project, repository, private, succeeded, branch, commit_sha, files, message, "
            "timestamp FROM publications WHERE ? IN ('', project_key) ORDER BY id DESC LIMIT ?",
            (project_key, limit))
        return [Publication(**{**dict(row), "private": bool(row["private"]),
                               "succeeded": bool(row["succeeded"])}) for row in rows]

    # --- Synchronization ------------------------------------------------------------------

    def set_sync_error(self, key: str, message: str) -> None:
        self._db.execute("UPDATE projects SET sync_error = ? WHERE key = ?", (message, key))

    def sync_rules(self) -> dict[str, SyncRule]:
        rows = self._db.execute("SELECT * FROM sync_rules")
        return {row["project_key"]: SyncRule(**{**dict(row), "private": bool(row["private"]),
                                                "failing": bool(row["failing"])}) for row in rows}

    def save_sync_rule(self, rule: SyncRule) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO sync_rules (project_key, mode, interval_minutes, repository, private, "
            "branch, last_run, failing) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (rule.project_key, rule.mode, rule.interval_minutes, rule.repository, int(rule.private),
             rule.branch, rule.last_run, int(rule.failing)))

    def mark_sync_run(self, key: str, timestamp: float, failing: bool) -> None:
        self._db.execute("UPDATE sync_rules SET last_run = ?, failing = ? WHERE project_key = ?",
                         (timestamp, int(failing), key))

    def add_sync_run(self, run: SyncRun) -> None:
        self._db.execute(
            "INSERT INTO sync_runs (project_key, project, repository, trigger, outcome, message, pulled, pushed, "
            "timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run.project_key, run.project, run.repository, run.trigger, run.outcome, run.message, run.pulled,
             run.pushed, run.timestamp or time.time()))

    def sync_runs(self, project_key: str = "", limit: int = 200) -> list[SyncRun]:
        """Newest first, for one project or for all."""
        rows = self._db.execute(
            "SELECT project_key, project, repository, trigger, outcome, message, pulled, pushed, timestamp "
            "FROM sync_runs WHERE ? IN ('', project_key) ORDER BY id DESC LIMIT ?", (project_key, limit))
        return [SyncRun(**dict(row)) for row in rows]

    # --- Assistant ------------------------------------------------------------------------

    def add_draft(self, draft: Draft) -> int:
        """Keep the newest 100 answers."""
        cursor = self._db.execute(
            "INSERT INTO ai_drafts (project_key, project, task, model, text, outcome, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (draft.project_key, draft.project, draft.task, draft.model, draft.text, draft.outcome,
             draft.timestamp or time.time()))
        self._db.execute("DELETE FROM ai_drafts WHERE id <= ? - 100", (cursor.lastrowid,))
        return cursor.lastrowid

    def update_draft(self, draft_id: int, text: str, outcome: str) -> None:
        self._db.execute("UPDATE ai_drafts SET text = ?, outcome = ? WHERE id = ?", (text, outcome, draft_id))

    def drafts(self) -> list[Draft]:
        return [Draft(**dict(row)) for row in self._db.execute("SELECT * FROM ai_drafts ORDER BY id DESC")]

    def delete_drafts(self) -> None:
        self._db.execute("DELETE FROM ai_drafts")

    # --- Settings and activity ------------------------------------------------------------

    def get_setting(self, name: str, default: Any = None) -> Any:
        row = self._db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, name: str, value: Any) -> None:
        self._db.execute("INSERT INTO settings VALUES (?, ?) "
                         "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                         (name, json.dumps(value)))

    def log(self, message: str, level: str = "info") -> None:
        self.log_many([(level, message)])

    def log_many(self, entries: Iterable[tuple[str, str]]) -> None:
        now = time.time()
        self._db.executemany("INSERT INTO activity (timestamp, level, message) VALUES (?, ?, ?)",
                             [(now, level, message) for level, message in entries])
        self._db.execute("DELETE FROM activity WHERE id <= (SELECT MAX(id) FROM activity) - ?",
                         (ACTIVITY_LIMIT,))

    def activity(self, limit: int = 200) -> list[Activity]:
        rows = self._db.execute(
            "SELECT timestamp, level, message FROM activity ORDER BY id DESC LIMIT ?", (limit,))
        return [Activity(*row) for row in rows]
