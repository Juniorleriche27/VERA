"""Lightweight SQLite persistence for VERA V1 datasets and analysis history."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from threading import Lock
from typing import Any
from uuid import uuid4

import pandas as pd

from backend.data_preparation import prepare_dataset


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class VeraStore:
    """Thread-safe SQLite store for dataset metadata/files and verified analyses."""

    def __init__(self, db_path: str | Path = "storage/vera.db", data_dir: str | Path = "storage/datasets") -> None:
        self._in_memory = str(db_path) == ":memory:"
        self.db_path = ":memory:" if self._in_memory else str(Path(db_path))
        self.data_dir = Path(data_dir)
        self._lock = Lock()
        self._memory_frames: dict[str, pd.DataFrame] = {}
        self._memory_raw_files: dict[str, bytes] = {}
        self._memory_backups: dict[str, tuple[pd.DataFrame, dict[str, Any]]] = {}

        if not self._in_memory:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            self.data_dir.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS datasets (
                    dataset_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_url TEXT,
                    is_demo INTEGER NOT NULL DEFAULT 0,
                    profile_json TEXT NOT NULL,
                    warnings_json TEXT NOT NULL DEFAULT '[]',
                    sheet_name TEXT,
                    sheets_json TEXT NOT NULL DEFAULT '[]',
                    row_count INTEGER NOT NULL,
                    column_count INTEGER NOT NULL,
                    data_path TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_datasets_owner ON datasets(owner_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS analyses (
                    analysis_id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    question TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'ai',
                    succeeded INTEGER NOT NULL DEFAULT 0,
                    final_status TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_analyses_owner ON analyses(owner_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_analyses_dataset ON analyses(dataset_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS workspace_rules (
                    rule_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    file_type TEXT NOT NULL DEFAULT 'general',
                    name TEXT NOT NULL,
                    rule_type TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    current_version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rules_workspace ON workspace_rules(workspace_id, file_type, active);

                CREATE TABLE IF NOT EXISTS workspace_rule_versions (
                    version_id TEXT PRIMARY KEY,
                    rule_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    config_json TEXT NOT NULL,
                    change_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rule_versions_rule ON workspace_rule_versions(rule_id, version DESC);
                """
            )
            existing_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(datasets)").fetchall()
            }
            if "sheet_name" not in existing_cols:
                self._conn.execute("ALTER TABLE datasets ADD COLUMN sheet_name TEXT")
            if "sheets_json" not in existing_cols:
                self._conn.execute(
                    "ALTER TABLE datasets ADD COLUMN sheets_json TEXT NOT NULL DEFAULT '[]'"
                )
            self._conn.commit()

    def save_dataset(
        self,
        *,
        dataset_id: str,
        owner_id: str,
        filename: str,
        source_type: str,
        frame: pd.DataFrame,
        profile: dict[str, Any],
        source_url: str | None = None,
        is_demo: bool = False,
        warnings: list[str] | tuple[str, ...] = (),
        sheet_name: str | None = None,
        sheets: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
        raw_bytes: bytes | None = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        data_path: str | None = None
        if self._in_memory:
            self._memory_frames[dataset_id] = frame.copy(deep=True)
            if raw_bytes is not None:
                self._memory_raw_files[dataset_id] = raw_bytes
        else:
            csv_path = self.data_dir / f"{dataset_id}.csv"
            frame.to_csv(csv_path, index=False)
            data_path = str(csv_path)
            if raw_bytes is not None and source_type == "xlsx":
                xlsx_path = self.data_dir / f"{dataset_id}.xlsx"
                xlsx_path.write_bytes(raw_bytes)

        sheets_list = list(sheets)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO datasets (
                    dataset_id, owner_id, filename, source_type, source_url, is_demo,
                    profile_json, warnings_json, sheet_name, sheets_json,
                    row_count, column_count, data_path,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dataset_id) DO UPDATE SET
                    filename=excluded.filename,
                    source_type=excluded.source_type,
                    source_url=excluded.source_url,
                    profile_json=excluded.profile_json,
                    warnings_json=excluded.warnings_json,
                    sheet_name=excluded.sheet_name,
                    sheets_json=excluded.sheets_json,
                    row_count=excluded.row_count,
                    column_count=excluded.column_count,
                    data_path=excluded.data_path,
                    updated_at=excluded.updated_at
                """,
                (
                    dataset_id,
                    owner_id,
                    filename,
                    source_type,
                    source_url,
                    1 if is_demo else 0,
                    json.dumps(profile, ensure_ascii=False),
                    json.dumps(list(warnings), ensure_ascii=False),
                    sheet_name,
                    json.dumps(sheets_list, ensure_ascii=False),
                    int(profile.get("row_count", len(frame))),
                    int(profile.get("column_count", len(frame.columns))),
                    data_path,
                    now,
                    now,
                ),
            )
            self._conn.commit()

        return {
            "dataset_id": dataset_id,
            "owner_id": owner_id,
            "filename": filename,
            "source_type": source_type,
            "source_url": source_url,
            "is_demo": is_demo,
            "profile": profile,
            "warnings": list(warnings),
            "sheet_name": sheet_name,
            "sheets": sheets_list,
            "frame": frame,
            "created_at": now,
            "updated_at": now,
        }

    def get_raw_bytes(self, dataset_id: str) -> bytes | None:
        if dataset_id in self._memory_raw_files:
            return self._memory_raw_files[dataset_id]
        if not self._in_memory:
            xlsx_path = self.data_dir / f"{dataset_id}.xlsx"
            if xlsx_path.exists():
                return xlsx_path.read_bytes()
        return None

    def save_raw_backup_if_missing(
        self,
        dataset_id: str,
        frame: pd.DataFrame,
        profile: dict[str, Any],
    ) -> None:
        if self.has_raw_backup(dataset_id):
            return
        if self._in_memory:
            self._memory_backups[dataset_id] = (frame.copy(deep=True), json.loads(json.dumps(profile)))
        else:
            raw_csv = self.data_dir / f"{dataset_id}.raw.csv"
            raw_meta = self.data_dir / f"{dataset_id}.raw.profile.json"
            frame.to_csv(raw_csv, index=False)
            raw_meta.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")

    def has_raw_backup(self, dataset_id: str) -> bool:
        if self._in_memory:
            return dataset_id in self._memory_backups
        return (self.data_dir / f"{dataset_id}.raw.csv").exists()

    def restore_raw_backup(self, dataset_id: str) -> tuple[pd.DataFrame, dict[str, Any]] | None:
        if self._in_memory:
            item = self._memory_backups.pop(dataset_id, None)
            if item is None:
                return None
            return item[0].copy(deep=True), json.loads(json.dumps(item[1]))
        raw_csv = self.data_dir / f"{dataset_id}.raw.csv"
        raw_meta = self.data_dir / f"{dataset_id}.raw.profile.json"
        if not raw_csv.exists():
            return None
        loaded = pd.read_csv(raw_csv)
        profile = json.loads(raw_meta.read_text(encoding="utf-8")) if raw_meta.exists() else {}
        for col in profile.get("columns", ()):
            if col.get("role") == "time" and col.get("name") in loaded.columns:
                loaded[col["name"]] = pd.to_datetime(loaded[col["name"]], errors="coerce")
        try:
            frame = prepare_dataset(loaded).frame
        except Exception:
            frame = loaded
        raw_csv.unlink(missing_ok=True)
        raw_meta.unlink(missing_ok=True)
        return frame, profile

    def get_dataset(self, dataset_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM datasets WHERE dataset_id = ?", (dataset_id,)
            ).fetchone()
        if row is None:
            return None

        frame: pd.DataFrame | None = self._memory_frames.get(dataset_id)
        if frame is None and row["data_path"]:
            path = Path(row["data_path"])
            if path.exists():
                loaded = pd.read_csv(path)
                profile = json.loads(row["profile_json"])
                for col in profile.get("columns", ()):
                    if col.get("role") == "time" and col.get("name") in loaded.columns:
                        loaded[col["name"]] = pd.to_datetime(loaded[col["name"]], errors="coerce")
                try:
                    frame = prepare_dataset(loaded).frame
                except Exception:
                    frame = loaded
        if frame is None:
            return None

        return {
            "dataset_id": row["dataset_id"],
            "owner_id": row["owner_id"],
            "filename": row["filename"],
            "source_type": row["source_type"],
            "source_url": row["source_url"],
            "is_demo": bool(row["is_demo"]),
            "profile": json.loads(row["profile_json"]),
            "warnings": json.loads(row["warnings_json"] or "[]"),
            "sheet_name": row["sheet_name"],
            "sheets": json.loads(row["sheets_json"] or "[]"),
            "frame": frame,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_datasets(self, owner_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT dataset_id, owner_id, filename, source_type, source_url, is_demo,
                       row_count, column_count, warnings_json, sheet_name, sheets_json,
                       created_at, updated_at
                FROM datasets
                WHERE owner_id = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (owner_id, limit),
            ).fetchall()
        return [
            {
                "dataset_id": row["dataset_id"],
                "owner_id": row["owner_id"],
                "filename": row["filename"],
                "source_type": row["source_type"],
                "source_url": row["source_url"],
                "is_demo": bool(row["is_demo"]),
                "row_count": row["row_count"],
                "column_count": row["column_count"],
                "warnings": json.loads(row["warnings_json"] or "[]"),
                "sheet_name": row["sheet_name"],
                "sheets": json.loads(row["sheets_json"] or "[]"),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def delete_dataset(self, dataset_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT data_path FROM datasets WHERE dataset_id = ?", (dataset_id,)
            ).fetchone()
            if row is None:
                return False
            self._conn.execute("DELETE FROM datasets WHERE dataset_id = ?", (dataset_id,))
            self._conn.execute("DELETE FROM analyses WHERE dataset_id = ?", (dataset_id,))
            self._conn.commit()
        self._memory_frames.pop(dataset_id, None)
        self._memory_raw_files.pop(dataset_id, None)
        self._memory_backups.pop(dataset_id, None)
        if row["data_path"]:
            try:
                Path(row["data_path"]).unlink(missing_ok=True)
                parent = Path(row["data_path"]).parent
                (parent / f"{dataset_id}.xlsx").unlink(missing_ok=True)
                (parent / f"{dataset_id}.raw.csv").unlink(missing_ok=True)
                (parent / f"{dataset_id}.raw.profile.json").unlink(missing_ok=True)
            except OSError:
                pass
        return True

    def save_analysis(
        self,
        *,
        analysis_id: str,
        dataset_id: str,
        owner_id: str,
        question: str,
        payload: dict[str, Any],
        mode: str = "ai",
    ) -> None:
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO analyses (
                    analysis_id, dataset_id, owner_id, question, mode,
                    succeeded, final_status, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    analysis_id,
                    dataset_id,
                    owner_id,
                    question,
                    mode,
                    1 if payload.get("succeeded") else 0,
                    payload.get("final_status"),
                    json.dumps(payload, ensure_ascii=False),
                    now,
                ),
            )
            self._conn.commit()

    def get_analysis(self, analysis_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json, owner_id FROM analyses WHERE analysis_id = ?",
                (analysis_id,),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["payload_json"])

    def list_analyses(
        self,
        *,
        owner_id: str,
        dataset_id: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if dataset_id:
                rows = self._conn.execute(
                    """
                    SELECT analysis_id, dataset_id, question, mode, succeeded, final_status, created_at, payload_json
                    FROM analyses
                    WHERE owner_id = ? AND dataset_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (owner_id, dataset_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT analysis_id, dataset_id, question, mode, succeeded, final_status, created_at, payload_json
                    FROM analyses
                    WHERE owner_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (owner_id, limit),
                ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            brief = payload.get("decision_brief") or {}
            items.append(
                {
                    "analysis_id": row["analysis_id"],
                    "dataset_id": row["dataset_id"],
                    "question": row["question"],
                    "mode": row["mode"],
                    "succeeded": bool(row["succeeded"]),
                    "final_status": row["final_status"],
                    "headline": brief.get("headline") or brief.get("headline_fr") or "",
                    "created_at": row["created_at"],
                }
            )
        return items

    # ------------------------------------------------------------------
    # Workspace-scoped versioned business rules (Function 6)
    # ------------------------------------------------------------------
    def save_workspace_rule(
        self,
        *,
        workspace_id: str,
        file_type: str,
        name: str,
        rule_type: str,
        config: dict[str, Any],
        rule_id: str | None = None,
        change_note: str = "",
        active: bool = True,
    ) -> dict[str, Any]:
        now = _utc_now()
        cfg_json = json.dumps(config, ensure_ascii=False, sort_keys=True)
        with self._lock:
            existing = None
            if rule_id:
                existing = self._conn.execute(
                    "SELECT * FROM workspace_rules WHERE rule_id = ? AND workspace_id = ?",
                    (rule_id, workspace_id),
                ).fetchone()

            if existing is None:
                rid = rule_id or f"rule-{uuid4().hex[:10]}"
                version = 1
                self._conn.execute(
                    """
                    INSERT INTO workspace_rules (
                        rule_id, workspace_id, file_type, name, rule_type,
                        config_json, active, current_version, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (rid, workspace_id, file_type, name, rule_type, cfg_json, 1 if active else 0, version, now, now),
                )
            else:
                rid = existing["rule_id"]
                version = int(existing["current_version"]) + 1
                self._conn.execute(
                    """
                    UPDATE workspace_rules
                    SET file_type = ?, name = ?, rule_type = ?, config_json = ?,
                        active = ?, current_version = ?, updated_at = ?
                    WHERE rule_id = ? AND workspace_id = ?
                    """,
                    (file_type, name, rule_type, cfg_json, 1 if active else 0, version, now, rid, workspace_id),
                )

            self._conn.execute(
                """
                INSERT INTO workspace_rule_versions (
                    version_id, rule_id, version, config_json, change_note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (f"rv-{uuid4().hex[:10]}", rid, version, cfg_json, change_note or f"Version {version}", now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM workspace_rules WHERE rule_id = ?", (rid,)
            ).fetchone()

        return self._format_rule_row(row)

    def _format_rule_row(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "rule_id": row["rule_id"],
            "workspace_id": row["workspace_id"],
            "file_type": row["file_type"],
            "name": row["name"],
            "rule_type": row["rule_type"],
            "config": json.loads(row["config_json"]),
            "active": bool(row["active"]),
            "current_version": int(row["current_version"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_workspace_rules(
        self,
        *,
        workspace_id: str,
        file_type: str | None = None,
        include_inactive: bool = False,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM workspace_rules WHERE workspace_id = ?"
        params: list[Any] = [workspace_id]
        if file_type:
            query += " AND (file_type = ? OR file_type = 'general')"
            params.append(file_type)
        if not include_inactive:
            query += " AND active = 1"
        query += " ORDER BY updated_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [self._format_rule_row(r) for r in rows]

    def set_workspace_rule_active(
        self,
        *,
        workspace_id: str,
        rule_id: str,
        active: bool,
    ) -> dict[str, Any] | None:
        now = _utc_now()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM workspace_rules WHERE rule_id = ? AND workspace_id = ?",
                (rule_id, workspace_id),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE workspace_rules SET active = ?, updated_at = ? WHERE rule_id = ? AND workspace_id = ?",
                (1 if active else 0, now, rule_id, workspace_id),
            )
            self._conn.commit()
            updated = self._conn.execute(
                "SELECT * FROM workspace_rules WHERE rule_id = ?", (rule_id,)
            ).fetchone()
        return self._format_rule_row(updated)

    def get_workspace_rule_history(
        self,
        *,
        workspace_id: str,
        rule_id: str,
    ) -> list[dict[str, Any]]:
        with self._lock:
            owner_check = self._conn.execute(
                "SELECT 1 FROM workspace_rules WHERE rule_id = ? AND workspace_id = ?",
                (rule_id, workspace_id),
            ).fetchone()
            if owner_check is None:
                return []
            rows = self._conn.execute(
                """
                SELECT version_id, rule_id, version, config_json, change_note, created_at
                FROM workspace_rule_versions
                WHERE rule_id = ?
                ORDER BY version DESC
                """,
                (rule_id,),
            ).fetchall()
        return [
            {
                "version_id": r["version_id"],
                "rule_id": r["rule_id"],
                "version": int(r["version"]),
                "config": json.loads(r["config_json"]),
                "change_note": r["change_note"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
