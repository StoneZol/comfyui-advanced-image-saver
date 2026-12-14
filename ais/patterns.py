"""Saved filename patterns for the naming manager."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager

import folder_paths


@contextmanager
def database():
    directory = os.path.join(folder_paths.get_user_directory(), "advanced-image-saver")
    os.makedirs(directory, exist_ok=True)
    connection = sqlite3.connect(os.path.join(directory, "naming.sqlite3"), timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS patterns ("
            "id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, "
            "pattern TEXT NOT NULL)"
        )
        yield connection
        connection.commit()
    finally:
        connection.close()


def list_patterns() -> list[dict]:
    with database() as connection:
        rows = connection.execute(
            "SELECT id, name, pattern FROM patterns ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [dict(row) for row in rows]


def save_pattern(name: str, pattern: str, pattern_id: int | None = None) -> dict | None:
    with database() as connection:
        if pattern_id is None:
            cursor = connection.execute(
                "INSERT INTO patterns (name, pattern) VALUES (?, ?)", (name, pattern)
            )
            pattern_id = cursor.lastrowid
        else:
            cursor = connection.execute(
                "UPDATE patterns SET name = ?, pattern = ? WHERE id = ?",
                (name, pattern, pattern_id),
            )
            if cursor.rowcount == 0:
                return None
        row = connection.execute(
            "SELECT id, name, pattern FROM patterns WHERE id = ?", (pattern_id,)
        ).fetchone()
        return dict(row)


def delete_pattern(pattern_id: int) -> bool:
    with database() as connection:
        return connection.execute(
            "DELETE FROM patterns WHERE id = ?", (pattern_id,)
        ).rowcount > 0
