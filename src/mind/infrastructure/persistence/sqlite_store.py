"""SQLite WAL repository for thoughts, embeddings, percepts, executions, and state."""
from __future__ import annotations

import contextlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Sequence

from mind.domain.models import (
    ControlState,
    DispatchState,
    Level,
    Percept,
    RhythmState,
    SenseKind,
    Thought,
    ThoughtStatus,
    valid_embedding,
)
from mind.domain.policies.time_window import make_tz

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS thoughts (
    id              TEXT PRIMARY KEY,
    date            TEXT NOT NULL,
    level           TEXT NOT NULL,
    content         TEXT NOT NULL,
    source          TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL,
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    last_seen_at    INTEGER NOT NULL,
    expires_at      INTEGER NOT NULL,
    seen_count      INTEGER NOT NULL DEFAULT 1,
    canonical_id    TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0,
    lease_until     INTEGER NOT NULL DEFAULT 0,
    last_attempt_at INTEGER NOT NULL DEFAULT 0,
    approved        INTEGER NOT NULL DEFAULT 0,
    notified        INTEGER NOT NULL DEFAULT 0,
    notified_at     INTEGER NOT NULL DEFAULT 0,
    status_reason   TEXT NOT NULL DEFAULT '',
    result_path     TEXT,
    result_sig      TEXT,
    result_attempt  INTEGER NOT NULL DEFAULT -1,
    done_at         INTEGER,
    archived        INTEGER NOT NULL DEFAULT 0,
    archived_at     INTEGER NOT NULL DEFAULT 0,
    auto_swept      INTEGER NOT NULL DEFAULT 0,
    percept_ids     TEXT NOT NULL DEFAULT '[]',
    feedback_json   TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_thoughts_active
    ON thoughts(archived, status, level);
CREATE INDEX IF NOT EXISTS idx_thoughts_date
    ON thoughts(date);
CREATE INDEX IF NOT EXISTS idx_thoughts_done_at
    ON thoughts(done_at);

CREATE TABLE IF NOT EXISTS embeddings (
    thought_id  TEXT PRIMARY KEY,
    model       TEXT NOT NULL,
    vector_json TEXT NOT NULL,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS percepts (
    id          TEXT PRIMARY KEY,
    sense       TEXT NOT NULL,
    kind        TEXT NOT NULL,
    summary     TEXT NOT NULL,
    observed_at INTEGER NOT NULL,
    expires_at  INTEGER NOT NULL,
    tags_json   TEXT NOT NULL DEFAULT '[]',
    meta_json   TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_percepts_observed
    ON percepts(observed_at DESC);

CREATE TABLE IF NOT EXISTS executions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    thought_id  TEXT NOT NULL,
    attempt     INTEGER NOT NULL,
    outcome     TEXT NOT NULL,
    summary     TEXT NOT NULL DEFAULT '',
    message_id  TEXT,
    raw_path    TEXT NOT NULL DEFAULT '',
    recorded_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS kv_state (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL DEFAULT 0
);
"""


class SqliteStore:
    """Single-file SQLite WAL store serving Thought/Percept/State repositories."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    # -- Row mapping ---------------------------------------------------------

    @staticmethod
    def _row_to_thought(row: sqlite3.Row) -> Thought:
        return Thought(
            id=row["id"],
            date=row["date"],
            level=Level(row["level"]),
            content=row["content"],
            source=row["source"] or "",
            status=ThoughtStatus(row["status"]),
            created_at=int(row["created_at"]),
            updated_at=int(row["updated_at"]),
            last_seen_at=int(row["last_seen_at"]),
            expires_at=int(row["expires_at"]),
            seen_count=int(row["seen_count"]),
            canonical_id=row["canonical_id"],
            attempts=int(row["attempts"]),
            lease_until=int(row["lease_until"]),
            last_attempt_at=int(row["last_attempt_at"]),
            approved=bool(row["approved"]),
            notified=bool(row["notified"]),
            notified_at=int(row["notified_at"]),
            status_reason=row["status_reason"] or "",
            result_path=row["result_path"],
            result_sig=row["result_sig"],
            result_attempt=int(row["result_attempt"]),
            done_at=int(row["done_at"]) if row["done_at"] is not None else None,
            archived=bool(row["archived"]),
            archived_at=int(row["archived_at"]),
            auto_swept=bool(row["auto_swept"]),
            percept_ids=tuple(json.loads(row["percept_ids"] or "[]")),
            feedback=list(json.loads(row["feedback_json"] or "[]")),
        )

    @staticmethod
    def _thought_params(t: Thought) -> tuple[Any, ...]:
        return (
            t.id,
            t.date,
            t.level.value,
            t.content,
            t.source,
            t.status.value,
            t.created_at,
            t.updated_at,
            t.last_seen_at,
            t.expires_at,
            t.seen_count,
            t.canonical_id,
            t.attempts,
            t.lease_until,
            t.last_attempt_at,
            1 if t.approved else 0,
            1 if t.notified else 0,
            t.notified_at,
            t.status_reason,
            t.result_path,
            t.result_sig,
            t.result_attempt,
            t.done_at,
            1 if t.archived else 0,
            t.archived_at,
            1 if t.auto_swept else 0,
            json.dumps(list(t.percept_ids), ensure_ascii=False),
            json.dumps(t.feedback, ensure_ascii=False),
        )

    # -- ThoughtRepository ---------------------------------------------------

    def get(self, thought_id: str) -> Thought | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM thoughts WHERE id = ?", (thought_id,)
            ).fetchone()
            return self._row_to_thought(row) if row else None

    def find_by_prefix(self, prefix: str) -> Thought:
        needle = (prefix or "").strip()
        if not needle:
            raise ValueError("empty id")
        with self._connect() as conn:
            exact = conn.execute(
                "SELECT * FROM thoughts WHERE id = ?", (needle,)
            ).fetchone()
            if exact:
                return self._row_to_thought(exact)
            rows = conn.execute(
                "SELECT * FROM thoughts WHERE id LIKE ?", (f"{needle}%",)
            ).fetchall()
            if len(rows) == 1:
                return self._row_to_thought(rows[0])
            if len(rows) > 1:
                raise ValueError(f"ambiguous id prefix: {needle}")
            raise KeyError(f"thought not found: {needle}")

    def upsert(self, thought: Thought) -> None:
        self.save_many([thought])

    def save_many(self, thoughts: Sequence[Thought]) -> None:
        if not thoughts:
            return
        with self._connect() as conn:
            self._write_thoughts(conn, thoughts)

    def _write_thoughts(self, conn: sqlite3.Connection, thoughts: Sequence[Thought]) -> None:
        sql = """
        INSERT INTO thoughts (
            id, date, level, content, source, status,
            created_at, updated_at, last_seen_at, expires_at,
            seen_count, canonical_id, attempts, lease_until, last_attempt_at,
            approved, notified, notified_at, status_reason,
            result_path, result_sig, result_attempt, done_at,
            archived, archived_at, auto_swept, percept_ids, feedback_json
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET
            date=excluded.date,
            level=excluded.level,
            content=excluded.content,
            source=excluded.source,
            status=excluded.status,
            created_at=excluded.created_at,
            updated_at=excluded.updated_at,
            last_seen_at=excluded.last_seen_at,
            expires_at=excluded.expires_at,
            seen_count=excluded.seen_count,
            canonical_id=excluded.canonical_id,
            attempts=excluded.attempts,
            lease_until=excluded.lease_until,
            last_attempt_at=excluded.last_attempt_at,
            approved=excluded.approved,
            notified=excluded.notified,
            notified_at=excluded.notified_at,
            status_reason=excluded.status_reason,
            result_path=excluded.result_path,
            result_sig=excluded.result_sig,
            result_attempt=excluded.result_attempt,
            done_at=excluded.done_at,
            archived=excluded.archived,
            archived_at=excluded.archived_at,
            auto_swept=excluded.auto_swept,
            percept_ids=excluded.percept_ids,
            feedback_json=excluded.feedback_json
        """
        conn.executemany(sql, [self._thought_params(t) for t in thoughts])

    def list_active(self) -> list[Thought]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM thoughts WHERE archived = 0 ORDER BY created_at ASC"
            ).fetchall()
            return [self._row_to_thought(r) for r in rows]

    def list_by_status(
        self, statuses: Sequence[ThoughtStatus], include_archived: bool = False
    ) -> list[Thought]:
        if not statuses:
            return []
        placeholders = ",".join("?" for _ in statuses)
        arch_clause = "" if include_archived else "AND archived = 0"
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM thoughts WHERE status IN ({placeholders}) {arch_clause} "
                "ORDER BY created_at ASC",
                tuple(s.value for s in statuses),
            ).fetchall()
            return [self._row_to_thought(r) for r in rows]

    def list_resonance_candidates(self, done_since_ms: int) -> list[Thought]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM thoughts WHERE "
                "(archived = 0 AND status IN ('pending', 'executing', 'observing', 'dormant')) "
                "OR (status = 'done' AND done_at IS NOT NULL AND done_at >= ?)",
                (done_since_ms,),
            ).fetchall()
            return [self._row_to_thought(r) for r in rows]

    def list_created_on_day(self, day: str) -> list[Thought]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM thoughts WHERE date = ? ORDER BY created_at ASC",
                (day,),
            ).fetchall()
            return [self._row_to_thought(r) for r in rows]

    def list_done_on_day(self, day: str, tz_offset_hours: int = 8) -> list[Thought]:
        tz = make_tz(tz_offset_hours)
        start_dt = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=tz)
        start_ms = int(start_dt.timestamp() * 1000)
        end_ms = start_ms + 86_400_000
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM thoughts WHERE status = 'done' "
                "AND done_at IS NOT NULL AND done_at >= ? AND done_at < ? "
                "ORDER BY done_at ASC",
                (start_ms, end_ms),
            ).fetchall()
            return [self._row_to_thought(r) for r in rows]

    def get_embedding(self, thought_id: str, model: str | None = None) -> list[float] | None:
        with self._connect() as conn:
            if model is not None:
                row = conn.execute(
                    "SELECT vector_json FROM embeddings WHERE thought_id = ? AND model = ?",
                    (thought_id, model),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT vector_json FROM embeddings WHERE thought_id = ?", (thought_id,)
                ).fetchone()
            if not row:
                return None
            try:
                vec = json.loads(row["vector_json"])
                return vec if valid_embedding(vec) else None
            except json.JSONDecodeError:
                return None

    def save_embedding(
        self, thought_id: str, model: str, vector: list[float], now_ms: int
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO embeddings (thought_id, model, vector_json, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(thought_id) DO UPDATE SET "
                "model=excluded.model, vector_json=excluded.vector_json, created_at=excluded.created_at",
                (thought_id, model, json.dumps(vector), now_ms),
            )

    def prune_archived_embeddings(self, older_than_ms: int) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM embeddings WHERE thought_id IN ("
                "  SELECT id FROM thoughts WHERE archived = 1 AND archived_at < ?"
                ")",
                (older_than_ms,),
            )
            return int(cur.rowcount or 0)

    def record_execution(
        self,
        thought_id: str,
        attempt: int,
        outcome: str,
        summary: str,
        message_id: str | None,
        raw_path: str,
        recorded_at: int,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO executions "
                "(thought_id, attempt, outcome, summary, message_id, raw_path, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (thought_id, attempt, outcome, summary, message_id, raw_path, recorded_at),
            )

    # -- PerceptRepository ---------------------------------------------------

    def save_percepts(self, percepts: Sequence[Percept]) -> None:
        if not percepts:
            return
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO percepts "
                "(id, sense, kind, summary, observed_at, expires_at, tags_json, meta_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        p.id,
                        p.sense,
                        p.kind.value,
                        p.summary,
                        p.observed_at,
                        p.expires_at,
                        json.dumps(list(p.tags), ensure_ascii=False),
                        json.dumps(p.metadata, ensure_ascii=False),
                    )
                    for p in percepts
                ],
            )

    def list_recent_percepts(self, now_ms: int, limit: int = 10) -> list[Percept]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM percepts WHERE expires_at > ? "
                "ORDER BY observed_at DESC LIMIT ?",
                (now_ms, limit),
            ).fetchall()
            return [
                Percept(
                    id=r["id"],
                    sense=r["sense"],
                    kind=SenseKind(r["kind"]),
                    summary=r["summary"],
                    observed_at=int(r["observed_at"]),
                    expires_at=int(r["expires_at"]),
                    tags=tuple(json.loads(r["tags_json"] or "[]")),
                    metadata=dict(json.loads(r["meta_json"] or "{}")),
                )
                for r in rows
            ]

    def prune_expired_percepts(self, now_ms: int) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM percepts WHERE expires_at <= ?", (now_ms,))
            return int(cur.rowcount or 0)

    # -- StateRepository -----------------------------------------------------

    def get_json(self, key: str, default: dict | None = None) -> dict:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM kv_state WHERE key = ?", (key,)
            ).fetchone()
            if not row:
                return dict(default) if default is not None else {}
            try:
                data = json.loads(row["value_json"])
                return data if isinstance(data, dict) else (dict(default) if default else {})
            except json.JSONDecodeError:
                return dict(default) if default is not None else {}

    def set_json(self, key: str, value: dict, now_ms: int = 0) -> None:
        with self._connect() as conn:
            self._write_json(conn, key, value, now_ms)

    @staticmethod
    def _write_json(conn: sqlite3.Connection, key: str, value: dict, now_ms: int) -> None:
        conn.execute(
            "INSERT INTO kv_state (key, value_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), now_ms),
        )

    def commit_inbox(self, thoughts: Sequence[Thought], marker: dict, now_ms: int) -> None:
        with self._connect() as conn:
            if thoughts:
                self._write_thoughts(conn, thoughts)
            self._write_json(conn, "processed_inbox", marker, now_ms)

    def load_control(self) -> ControlState:
        d = self.get_json("control")
        return ControlState(
            paused=d.get("paused") is True,
            direction=str(d.get("direction") or ""),
            updated_at=int(d.get("updated_at") or 0),
        )

    def save_control(self, state: ControlState) -> None:
        self.set_json(
            "control",
            {
                "paused": state.paused,
                "direction": state.direction,
                "updated_at": state.updated_at,
            },
            now_ms=state.updated_at,
        )

    def load_rhythm(self, day: str) -> RhythmState:
        d = self.get_json("rhythm")
        if d.get("day") != day:
            return RhythmState(
                day=day,
                fire_count=0,
                next_pulse_at=int(d.get("next_pulse_at") or 0),
                last_pulse_at=int(d.get("last_pulse_at") or 0),
                last_sweep_day=str(d.get("last_sweep_day") or ""),
                synced_model=str(d.get("synced_model") or ""),
            )
        return RhythmState(
            day=day,
            fire_count=int(d.get("fire_count") or 0),
            next_pulse_at=int(d.get("next_pulse_at") or 0),
            last_pulse_at=int(d.get("last_pulse_at") or 0),
            last_sweep_day=str(d.get("last_sweep_day") or ""),
            synced_model=str(d.get("synced_model") or ""),
        )

    def save_rhythm(self, state: RhythmState) -> None:
        self.set_json(
            "rhythm",
            {
                "day": state.day,
                "fire_count": state.fire_count,
                "next_pulse_at": state.next_pulse_at,
                "last_pulse_at": state.last_pulse_at,
                "last_sweep_day": state.last_sweep_day,
                "synced_model": state.synced_model,
            },
            now_ms=state.last_pulse_at,
        )

    def load_dispatch(
        self, day: str, recent_horizon_ms: int, now_ms: int
    ) -> DispatchState:
        d = self.get_json("dispatch")
        kept = [
            item
            for item in d.get("recent_executed", [])
            if isinstance(item, dict) and now_ms - int(item.get("ts", 0)) < recent_horizon_ms
        ]
        if d.get("day") != day:
            return DispatchState(
                day=day,
                exec_count=0,
                l0_count=0,
                task_count=0,
                last_l0_at=int(d.get("last_l0_at") or 0),
                last_task_at=int(d.get("last_task_at") or 0),
                last_exec_at=int(d.get("last_exec_at") or 0),
                recent_executed=kept,
                updated_at=now_ms,
            )
        return DispatchState(
            day=day,
            exec_count=int(d.get("exec_count") or 0),
            l0_count=int(d.get("l0_count") or 0),
            task_count=int(d.get("task_count") or 0),
            # Old daily counters did not distinguish L1 from approved L2.
            l1_count=int(d.get("l1_count", d.get("task_count")) or 0),
            last_l0_at=int(d.get("last_l0_at") or 0),
            last_task_at=int(d.get("last_task_at") or 0),
            last_exec_at=int(d.get("last_exec_at") or 0),
            recent_executed=kept,
            updated_at=int(d.get("updated_at") or now_ms),
        )

    def save_dispatch(self, state: DispatchState, *, thought: Thought | None = None) -> None:
        with self._connect() as conn:
            if thought is not None:
                self._write_thoughts(conn, [thought])
            self._write_json(conn, "dispatch", vars(state), state.updated_at)


class SqlitePerceptAdapter:
    """Thin adapter exposing PerceptRepository method names over SqliteStore."""

    def __init__(self, store: SqliteStore) -> None:
        self._store = store

    def save_many(self, percepts: Sequence[Percept]) -> None:
        self._store.save_percepts(percepts)

    def list_recent(self, now_ms: int, limit: int = 10) -> list[Percept]:
        return self._store.list_recent_percepts(now_ms, limit)

    def prune_expired(self, now_ms: int) -> int:
        return self._store.prune_expired_percepts(now_ms)
