"""SQLite database layer — async CRUD for sessions, messages, traces, outputs."""

import os
from datetime import datetime
from pathlib import Path

import aiosqlite

DB_PATH = Path(__file__).parent.parent.parent / "research.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT '',
    state       TEXT NOT NULL DEFAULT 'planning',   -- planning | executing | presentation
    plan        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    role        TEXT NOT NULL,   -- system | user | assistant | tool
    content     TEXT NOT NULL DEFAULT '',
    tool_call_id TEXT,
    metadata    TEXT,            -- JSON blob for tool_calls, etc.
    created_at  TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS traces (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    step        INTEGER NOT NULL,
    tool_name   TEXT NOT NULL,
    tool_args   TEXT NOT NULL DEFAULT '{}',
    tool_result TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER,
    created_at  TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS outputs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    filename    TEXT NOT NULL,
    file_size   INTEGER NOT NULL DEFAULT 0,
    file_type   TEXT NOT NULL DEFAULT 'text/plain',
    created_at  TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
    UNIQUE(session_id, filename)
);

CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
CREATE INDEX IF NOT EXISTS idx_traces_session ON traces(session_id);
CREATE INDEX IF NOT EXISTS idx_outputs_session ON outputs(session_id);
"""


async def init_db():
    """Create tables if they don't exist."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        await db.commit()


# ── Sessions ──────────────────────────────────────────────────────────────────

async def create_session(session_id: str, title: str = "") -> dict:
    now = datetime.utcnow().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO sessions (id, title, state, created_at, updated_at) VALUES (?, ?, 'planning', ?, ?)",
            (session_id, title, now, now),
        )
        await db.commit()
    return {"id": session_id, "title": title, "state": "planning", "plan": "", "created_at": now, "updated_at": now}


async def get_session(session_id: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,))
        row = await cursor.fetchone()
        if row:
            return dict(row)
    return None


async def list_sessions() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM sessions ORDER BY updated_at DESC")
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


async def update_session_state(session_id: str, state: str, plan: str = None) -> dict | None:
    now = datetime.utcnow().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        if plan is not None:
            await db.execute(
                "UPDATE sessions SET state = ?, plan = ?, updated_at = ? WHERE id = ?",
                (state, plan, now, session_id),
            )
        else:
            await db.execute(
                "UPDATE sessions SET state = ?, updated_at = ? WHERE id = ?",
                (state, now, session_id),
            )
        await db.commit()
    return await get_session(session_id)


async def update_session_title(session_id: str, title: str) -> dict | None:
    now = datetime.utcnow().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
            (title, now, session_id),
        )
        await db.commit()
    return await get_session(session_id)


async def delete_session(session_id: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        await db.commit()
        return cursor.rowcount > 0


# ── Messages ──────────────────────────────────────────────────────────────────

async def add_message(session_id: str, role: str, content: str, tool_call_id: str = None, metadata: str = None) -> int:
    now = datetime.utcnow().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO messages (session_id, role, content, tool_call_id, metadata, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, role, content, tool_call_id, metadata, now),
        )
        await db.commit()
        return cursor.lastrowid


async def get_messages(session_id: str) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


# ── Traces ────────────────────────────────────────────────────────────────────

async def add_trace(session_id: str, step: int, tool_name: str, tool_args: str, tool_result: str, duration_ms: int = None) -> int:
    now = datetime.utcnow().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO traces (session_id, step, tool_name, tool_args, tool_result, duration_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (session_id, step, tool_name, tool_args, tool_result, duration_ms, now),
        )
        await db.commit()
        return cursor.lastrowid


async def get_traces(session_id: str) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM traces WHERE session_id = ? ORDER BY step ASC",
            (session_id,),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


# ── Outputs ───────────────────────────────────────────────────────────────────

async def add_output(session_id: str, filename: str, file_size: int, file_type: str = "text/plain") -> int:
    now = datetime.utcnow().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT OR REPLACE INTO outputs (session_id, filename, file_size, file_type, created_at) VALUES (?, ?, ?, ?, ?)",
            (session_id, filename, file_size, file_type, now),
        )
        await db.commit()
        return cursor.lastrowid


async def get_outputs(session_id: str) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM outputs WHERE session_id = ? ORDER BY created_at ASC",
            (session_id,),
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]
