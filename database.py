import os
import secrets
from contextlib import contextmanager
import sqlite3
from pathlib import Path
from security import hashpw

DB = os.getenv("DB_PATH", "data/escala.db")
Path(DB).parent.mkdir(parents=True, exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE,
    password TEXT,
    role TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    uid INTEGER,
    expires TEXT
);

CREATE TABLE IF NOT EXISTS login_attempts (
    username TEXT NOT NULL,
    ip TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    blocked_until TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (username, ip)
);

CREATE TABLE IF NOT EXISTS employees (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    active INTEGER DEFAULT 1,
    day INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS absences (
    id INTEGER PRIMARY KEY,
    employee INTEGER REFERENCES employees(id),
    start TEXT,
    end TEXT,
    kind TEXT
);

CREATE TABLE IF NOT EXISTS holidays (
    day TEXT PRIMARY KEY,
    name TEXT
);

CREATE TABLE IF NOT EXISTS shifts (
    day TEXT,
    slot INTEGER,
    employee INTEGER REFERENCES employees(id),
    name TEXT,
    off TEXT,
    hours TEXT,
    PRIMARY KEY (day, slot)
);

CREATE TABLE IF NOT EXISTS months (
    month TEXT PRIMARY KEY,
    notes TEXT DEFAULT '',
    locked INTEGER DEFAULT 0
);
"""


def db():
    c = sqlite3.connect(DB, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


@contextmanager
def connection():
    c = db()

    try:
        with c:
            yield c
    finally:
        c.close()


def init():
    with connection() as c:
        c.executescript(SCHEMA)

        columns = {
            column["name"]
            for column in c.execute("PRAGMA table_info(employees)")
        }

        if "morning" not in columns:
            c.execute(
                "ALTER TABLE employees ADD COLUMN morning INTEGER DEFAULT 1"
            )

        if "afternoon" not in columns:
            c.execute(
                "ALTER TABLE employees ADD COLUMN afternoon INTEGER DEFAULT 1"
            )

        if "overnight" not in columns:
            c.execute(
                "ALTER TABLE employees ADD COLUMN overnight INTEGER DEFAULT 0"
            )

        shift_columns = {
            column["name"]
            for column in c.execute("PRAGMA table_info(shifts)")
        }

        if "off_status" not in shift_columns:
            c.execute(
                "ALTER TABLE shifts ADD COLUMN off_status TEXT"
            )

        if "original_off" not in shift_columns:
            c.execute(
                "ALTER TABLE shifts ADD COLUMN original_off TEXT"
            )

        if "authorized_by" not in shift_columns:
            c.execute(
                """
                ALTER TABLE shifts
                ADD COLUMN authorized_by INTEGER REFERENCES users(id)
                """
            )

        if "authorized_at" not in shift_columns:
            c.execute(
                "ALTER TABLE shifts ADD COLUMN authorized_at TEXT"
            )

        if "authorization_reason" not in shift_columns:
            c.execute(
                """
                ALTER TABLE shifts
                ADD COLUMN authorization_reason TEXT
                """
            )

        if not c.execute("SELECT 1 FROM users").fetchone():
            configured_password = os.getenv("ADMIN_PASSWORD")
            password = configured_password or secrets.token_urlsafe(15)

            c.execute(
                "INSERT INTO users(name,password,role) VALUES(?,?,?)",
                ("admin", hashpw(password), "admin"),
            )

            if configured_password:
                print("Administrador criado com sucesso.", flush=True)
            else:
                print("Senha inicial admin:", password, flush=True)
