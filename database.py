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
    c.execute("PRAGMA recursive_triggers=ON")
    return c


@contextmanager
def connection():
    c = db()

    try:
        with c:
            yield c
    finally:
        c.close()


def ensure_indexes(c):
    statements = (
        """
        CREATE UNIQUE INDEX IF NOT EXISTS
        uq_shifts_employee_day
        ON shifts(employee, day)
        WHERE employee IS NOT NULL
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS
        uq_shifts_employee_off
        ON shifts(employee, off)
        WHERE employee IS NOT NULL
        AND off IS NOT NULL AND off <> ''
        """,
        """
        CREATE INDEX IF NOT EXISTS
        idx_absences_employee_period
        ON absences(employee, start, end)
        """,
        """
        CREATE INDEX IF NOT EXISTS
        idx_sessions_uid
        ON sessions(uid)
        """,
        """
        CREATE INDEX IF NOT EXISTS
        idx_sessions_expires
        ON sessions(expires)
        """,
        """
        CREATE INDEX IF NOT EXISTS
        idx_shifts_original_off
        ON shifts(original_off)
        """,
    )

    for statement in statements:
        c.execute(statement)


def ensure_constraints(c):
    rules = {
        "users": """
            NEW.name IS NULL
            OR TRIM(NEW.name) = ''
            OR NEW.password IS NULL
            OR NEW.password = ''
            OR NEW.role IS NULL
            OR NEW.role NOT IN ('admin', 'editor', 'viewer')
        """,
        "sessions": """
            NEW.token IS NULL
            OR TRIM(NEW.token) = ''
            OR NEW.uid IS NULL
            OR NEW.expires IS NULL
            OR NOT EXISTS (
                SELECT 1 FROM users WHERE id=NEW.uid
            )
        """,
        "employees": """
            TRIM(NEW.name) = ''
            OR NEW.active IS NULL
            OR NEW.active NOT IN (0, 1)
            OR NEW.day IS NULL
            OR NEW.day NOT BETWEEN 1 AND 6
            OR typeof(NEW.day) <> 'integer'
            OR NEW.morning IS NULL
            OR NEW.afternoon IS NULL
            OR NEW.overnight IS NULL
            OR NOT (
                (NEW.morning=1 AND NEW.afternoon=1
                 AND NEW.overnight=0)
                OR
                (NEW.morning=0 AND NEW.afternoon=0
                 AND NEW.overnight=1)
            )
        """,
        "absences": """
            NEW.employee IS NULL
            OR NEW.start IS NULL
            OR NEW.end IS NULL
            OR date(NEW.start, '+0 days') IS NULL
            OR date(NEW.start, '+0 days') <> NEW.start
            OR date(NEW.end, '+0 days') IS NULL
            OR date(NEW.end, '+0 days') <> NEW.end
            OR NEW.start > NEW.end
            OR NEW.kind IS NULL
            OR NEW.kind NOT IN (
                'Folga', 'Férias', 'Afastamento'
            )
        """,
        "holidays": """
            NEW.day IS NULL
            OR date(NEW.day, '+0 days') IS NULL
            OR date(NEW.day, '+0 days') <> NEW.day
            OR NEW.name IS NULL
            OR TRIM(NEW.name) = ''
        """,
        "shifts": """
            NEW.day IS NULL
            OR date(NEW.day, '+0 days') IS NULL
            OR date(NEW.day, '+0 days') <> NEW.day
            OR NEW.slot IS NULL
            OR NEW.slot NOT IN (0, 1, 2, 3, 4, 5)
            OR (
                NEW.off IS NOT NULL
                AND NEW.off <> ''
                AND (
                    date(NEW.off, '+0 days') IS NULL
                    OR date(NEW.off, '+0 days') <> NEW.off
                )
            )
            OR (
                NEW.original_off IS NOT NULL
                AND NEW.original_off <> ''
                AND (
                    date(NEW.original_off, '+0 days') IS NULL
                    OR date(NEW.original_off, '+0 days')
                        <> NEW.original_off
                )
            )
        """,
        "months": """
            NEW.month IS NULL
            OR length(NEW.month) <> 7
            OR date(NEW.month || '-01', '+0 days') IS NULL
            OR strftime('%Y-%m', NEW.month || '-01')
                <> NEW.month
            OR NEW.locked IS NULL
            OR NEW.locked NOT IN (0, 1)
        """,
    }

    for table, condition in rules.items():
        for operation in ("INSERT", "UPDATE"):
            trigger = f"validate_{table}_{operation.lower()}"

            definition = f"""
                CREATE TRIGGER {trigger}
                BEFORE {operation} ON {table}
                WHEN {condition}
                BEGIN
                    SELECT RAISE(ABORT, 'Registro invalido');
                END
            """

            existing = c.execute(
                """
                SELECT sql FROM sqlite_master
                WHERE type='trigger' AND name=?
                """,
                (trigger,),
            ).fetchone()

            if existing:
                current = " ".join(existing["sql"].split())
                expected = " ".join(definition.split())

                if current == expected:
                    continue

                c.execute(f"DROP TRIGGER IF EXISTS {trigger}")

            c.execute(definition)

    c.execute(
        """
        CREATE TRIGGER IF NOT EXISTS protect_user_sessions
        BEFORE DELETE ON users
        WHEN EXISTS (
            SELECT 1 FROM sessions WHERE uid=OLD.id
        )
        BEGIN
            SELECT RAISE(ABORT, 'Usuario possui sessoes');
        END
        """
    )

    c.execute(
        """
        CREATE TRIGGER IF NOT EXISTS protect_user_id
        BEFORE UPDATE OF id ON users
        WHEN NEW.id IS NOT OLD.id
        AND EXISTS (
            SELECT 1 FROM sessions WHERE uid=OLD.id
        )
        BEGIN
            SELECT RAISE(ABORT, 'Usuario possui sessoes');
        END
        """
    )


def init():
    with connection() as c:
        c.execute("BEGIN IMMEDIATE")

        for statement in SCHEMA.split(";"):
            if statement.strip():
                c.execute(statement)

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

        ensure_indexes(c)
        ensure_constraints(c)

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
