from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable

from scraper import Expert


def connect(database_path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def database(database_path: str | Path):
    connection = connect(database_path)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_database(database_path: str | Path) -> None:
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    with database(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS experts (
                id INTEGER PRIMARY KEY,
                identity_key TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                organization TEXT NOT NULL,
                source_url TEXT NOT NULL,
                collected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


def save_experts(
    database_path: str | Path, experts: Iterable[Expert], mode: str
) -> int:
    if mode not in {"retain", "replace"}:
        raise ValueError("Save mode must be retain or replace.")
    records = list(experts)
    if not records:
        return 0

    with database(database_path) as connection:
        if mode == "replace":
            connection.execute("DELETE FROM experts")
            connection.executemany(
                """
                INSERT INTO experts (identity_key, name, role, organization, source_url)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        expert.identity_key,
                        expert.name,
                        expert.role,
                        expert.organization,
                        expert.source_url,
                    )
                    for expert in records
                ],
            )
        else:
            connection.executemany(
                """
                INSERT INTO experts (identity_key, name, role, organization, source_url)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(identity_key) DO NOTHING
                """,
                [
                    (
                        expert.identity_key,
                        expert.name,
                        expert.role,
                        expert.organization,
                        expert.source_url,
                    )
                    for expert in records
                ],
            )
        return connection.execute("SELECT COUNT(*) FROM experts").fetchone()[0]


def list_experts(database_path: str | Path) -> list[dict[str, str]]:
    with database(database_path) as connection:
        rows = connection.execute(
            """
            SELECT name, role, organization, source_url, collected_at
            FROM experts
            ORDER BY name COLLATE NOCASE, organization COLLATE NOCASE
            """
        ).fetchall()
    return [dict(row) for row in rows]
