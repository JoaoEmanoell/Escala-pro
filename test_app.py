import datetime as dt
from actions import save_holiday
from actions import remove_holiday
import tempfile
import unittest
import json
import threading
import sqlite3

from pathlib import Path
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from app import Handler

import database
import schedule

from actions import (
    update_schedule,
    generate_schedule,
    save_employee,
    toggle_employee,
    authorize_off,
    save_absence,
    remove_absence,
)

from exports import export_excel

from security import (
    hashpw,
    is_login_blocked,
    register_failed_login,
    clear_login_attempts,
)


class ScheduleTests(unittest.TestCase):
    def test_api_real_database_lock(self):
        self.c.execute(
            """
            INSERT INTO sessions(token, uid, expires)
            VALUES ('test-token', 1, '2099-01-01')
            """
        )

        port = self.start_test_server()
        original_db = database.db

        def fast_db():
            c = original_db()
            c.execute("PRAGMA busy_timeout=100")
            return c

        def request_employee():
            conn = HTTPConnection(
                "127.0.0.1", port, timeout=10
            )

            try:
                conn.request(
                    "POST",
                    "/api/employee",
                    body=json.dumps({
                        "name": "Teste bloqueio real",
                        "day": 1,
                        "morning": 1,
                        "afternoon": 1,
                        "overnight": 0,
                    }),
                    headers={
                        "Content-Type": "application/json",
                        "Cookie": "session=test-token",
                        "X-CSRF": "test-token",
                    },
                )

                response = conn.getresponse()

                return (
                    response.status,
                    json.loads(response.read()),
                    response.getheader("Retry-After"),
                )
            finally:
                conn.close()

        with patch("database.db", side_effect=fast_db):
            self.c.execute("BEGIN IMMEDIATE")

            try:
                status, data, retry = request_employee()

                self.assertEqual(status, 503)
                self.assertEqual(retry, "2")
                self.assertFalse(data.get("ok", False))
            finally:
                self.c.rollback()

            status, data, _ = request_employee()

            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])

        count = self.c.execute(
            """
            SELECT COUNT(*) FROM employees
            WHERE name='Teste bloqueio real'
            """
        ).fetchone()[0]

        self.assertEqual(count, 1)

    def test_api_database_error_responses(self):
        import sqlite3

        self.c.execute(
            """
            INSERT INTO sessions(token, uid, expires)
            VALUES ('test-token', 1, '2099-01-01')
            """
        )

        port = self.start_test_server()

        busy = sqlite3.OperationalError("database is locked")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY

        locked = sqlite3.OperationalError("table is locked")
        locked.sqlite_errorcode = sqlite3.SQLITE_LOCKED

        cases = (
            (sqlite3.IntegrityError("Detalhe interno"), 409),
            (sqlite3.OperationalError("Detalhe interno"), 500),
            (sqlite3.DatabaseError("Detalhe interno"), 500),
            (busy, 503),
            (locked, 503),
            (KeyError("Campo interno"), 400),
        )

        for error, expected in cases:
            with self.subTest(status=expected, error=error):
                with patch("app.save_employee", side_effect=error):
                    conn = HTTPConnection(
                        "127.0.0.1", port, timeout=10
                    )

                    try:
                        conn.request(
                            "POST",
                            "/api/employee",
                            body="{}",
                            headers={
                                "Content-Type": "application/json",
                                "Cookie": "session=test-token",
                                "X-CSRF": "test-token",
                            },
                        )

                        response = conn.getresponse()
                        data = json.loads(response.read())

                        self.assertEqual(
                            response.status, expected
                        )
                        self.assertNotIn(
                            str(error), data["error"]
                        )
                        self.assertFalse(data.get("ok", False))

                        if expected == 503:
                            self.assertEqual(
                                response.getheader("Retry-After"),
                                "2",
                            )
                    finally:
                        conn.close()

    def test_api_commit_failure(self):
        import sqlite3

        self.c.execute(
            """
            INSERT INTO sessions(token, uid, expires)
            VALUES ('test-token', 1, '2099-01-01')
            """
        )

        port = self.start_test_server()

        class FailingConnection(sqlite3.Connection):
            def commit(self):
                raise sqlite3.OperationalError(
                    "Falha simulada no commit"
                )

        def failing_db():
            c = sqlite3.connect(
                database.DB,
                factory=FailingConnection,
            )
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA recursive_triggers=ON")
            return c

        with patch("database.db", side_effect=failing_db):
            conn = HTTPConnection("127.0.0.1", port, timeout=10)

            try:
                conn.request(
                    "POST",
                    "/api/employee",
                    body=json.dumps({
                        "name": "Teste commit",
                        "day": 1,
                        "morning": 1,
                        "afternoon": 1,
                        "overnight": 0,
                    }),
                    headers={
                        "Content-Type": "application/json",
                        "Cookie": "session=test-token",
                        "X-CSRF": "test-token",
                    },
                )

                response = conn.getresponse()
                data = json.loads(response.read())

                self.assertGreaterEqual(response.status, 400)
                self.assertFalse(data.get("ok", False))
            finally:
                conn.close()

        count = self.c.execute(
            """
            SELECT COUNT(*) FROM employees
            WHERE name='Teste commit'
            """
        ).fetchone()[0]

        self.assertEqual(count, 0)

    def test_api_transaction_rollback(self):
        self.c.execute(
            """
            INSERT INTO sessions(token, uid, expires)
            VALUES ('test-token', 1, '2099-01-01')
            """
        )

        port = self.start_test_server()

        def failing_action(c, x, u, action):
            c.execute(
                "INSERT INTO employees(name) VALUES ('Teste rollback')"
            )
            raise ValueError("Falha simulada")

        with patch("app.save_employee", side_effect=failing_action):
            conn = HTTPConnection("127.0.0.1", port, timeout=10)

            try:
                conn.request(
                    "POST",
                    "/api/employee",
                    body="{}",
                    headers={
                        "Content-Type": "application/json",
                        "Cookie": "session=test-token",
                        "X-CSRF": "test-token",
                    },
                )
                response = conn.getresponse()
                response.read()
                self.assertEqual(response.status, 400)
            finally:
                conn.close()

        count = self.c.execute(
            """
            SELECT COUNT(*) FROM employees
            WHERE name='Teste rollback'
            """
        ).fetchone()[0]

        self.assertEqual(count, 0)

    def test_api_login_session_persistence(self):
        port = self.start_test_server()

        status, data = self.login_request(
            port, "admin", "SenhaTemporariaTeste123!"
        )

        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

        count = self.c.execute(
            "SELECT COUNT(*) FROM sessions"
        ).fetchone()[0]

        self.assertEqual(count, 1)

    def test_api_concurrent_employee_creation(self):
        from concurrent.futures import ThreadPoolExecutor

        self.c.execute(
            """
            INSERT INTO sessions(token, uid, expires)
            VALUES ('test-token', 1, '2099-01-01')
            """
        )

        port = self.start_test_server()

        def create_employee():
            conn = HTTPConnection("127.0.0.1", port, timeout=10)

            try:
                conn.request(
                    "POST",
                    "/api/employee",
                    body=json.dumps({
                        "name": "Teste concorrencia",
                        "day": 1,
                        "morning": 1,
                        "afternoon": 1,
                        "overnight": 0,
                    }),
                    headers={
                        "Content-Type": "application/json",
                        "Cookie": "session=test-token",
                        "X-CSRF": "test-token",
                    },
                )
                response = conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=5) as executor:
            statuses = list(
                executor.map(
                    lambda _: create_employee(), range(5)
                )
            )

        self.assertEqual(statuses.count(200), 1)
        self.assertEqual(statuses.count(400), 4)

        count = self.c.execute(
            """
            SELECT COUNT(*) FROM employees
            WHERE name='Teste concorrencia'
            """
        ).fetchone()[0]

        self.assertEqual(count, 1)

    def test_database_invalid_absence_dates(self):
        periods = (
            ("2027-02-30", "2027-03-05"),
            ("2027-02-20", "2027-02-30"),
            ("invalid", "2027-03-05"),
        )

        for start, end in periods:
            with self.subTest(start=start, end=end):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.c.execute(
                        """
                        INSERT INTO absences(
                            employee, start, end, kind
                        )
                        VALUES (?, ?, ?, ?)
                        """,
                        (1, start, end, "Afastamento"),
                    )

    def test_database_invalid_off_dates(self):
        periods = (
            ("2027-02-30", None),
            (None, "2027-02-30"),
            ("invalid", None),
        )

        for off, original in periods:
            with self.subTest(off=off, original=original):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.c.execute(
                        """
                        INSERT INTO shifts(
                            day, slot, employee, off, original_off
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("2027-01-03", 3, 4, off, original),
                    )

    def test_database_invalid_calendar_date(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute(
                """
                INSERT INTO holidays(day, name)
                VALUES (?, ?)
                """,
                ("2027-02-30", "Data invalida"),
            )

    def test_database_invalid_month(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute(
                "INSERT INTO months(month) VALUES (?)",
                ("2027-13",),
            )

    def test_database_fractional_employee_day(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute(
                """
                UPDATE employees SET day=1.5
                WHERE id=1
                """
            )

    def test_database_replace_user_with_session(self):
        uid = self.c.execute(
            "SELECT id FROM users LIMIT 1"
        ).fetchone()[0]

        self.c.execute(
            """
            INSERT INTO sessions(token, uid, expires)
            VALUES (?, ?, ?)
            """,
            ("test-token", uid, "2027-01-01"),
        )

        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute(
                """
                INSERT OR REPLACE INTO users(name, password, role)
                SELECT name, password, role
                FROM users WHERE id=?
                """,
                (uid,),
            )

    def test_database_invalid_records(self):
        statements = (
            "INSERT INTO users(name) VALUES ('teste')",
            "INSERT INTO employees(name) VALUES ('')",
            "INSERT INTO employees(name, active) VALUES ('Teste', 2)",
            "INSERT INTO employees(name, day) VALUES ('Teste', 7)",
            "INSERT INTO absences(employee) VALUES (1)",
            "INSERT INTO holidays(day) VALUES ('2027-01-12')",
            "INSERT INTO shifts(day, slot) VALUES (NULL, 3)",
            "INSERT INTO shifts(day, slot) VALUES ('2027-01-03', 9)",
            "INSERT INTO months(month, locked) VALUES ('2027-01', 2)",
        )

        for statement in statements:
            with self.subTest(statement=statement):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.c.execute(statement)

    def test_database_invalid_updates(self):
        statements = (
            "UPDATE employees SET active=3 WHERE id=1",
            "UPDATE employees SET day=0 WHERE id=1",
            "UPDATE employees SET morning=1 WHERE id=1",
            "UPDATE users SET role='invalid'",
            "UPDATE users SET password=NULL",
        )

        for statement in statements:
            with self.subTest(statement=statement):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.c.execute(statement)

    def test_database_orphan_session(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute(
                """
                INSERT INTO sessions(token, uid, expires)
                VALUES (?, ?, ?)
                """,
                ("test-token", 999999, "2027-01-01"),
            )

    def test_database_protect_user_sessions(self):
        uid = self.c.execute(
            "SELECT id FROM users LIMIT 1"
        ).fetchone()[0]

        self.c.execute(
            """
            INSERT INTO sessions(token, uid, expires)
            VALUES (?, ?, ?)
            """,
            ("test-token", uid, "2027-01-01"),
        )

        statements = (
            "DELETE FROM users WHERE id=?",
            "UPDATE users SET id=999999 WHERE id=?",
        )

        for statement in statements:
            with self.subTest(statement=statement):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.c.execute(statement, (uid,))

    def test_database_invalid_session_update(self):
        uid = self.c.execute(
            "SELECT id FROM users LIMIT 1"
        ).fetchone()[0]

        self.c.execute(
            """
            INSERT INTO sessions(token, uid, expires)
            VALUES (?, ?, ?)
            """,
            ("test-token", uid, "2027-01-01"),
        )

        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute(
                """
                UPDATE sessions SET uid=999999
                WHERE token=?
                """,
                ("test-token",),
            )

    def setUp(self):
        clock = patch.object(
            schedule.dt, "date", wraps=dt.date
        )
        mock_date = clock.start()
        mock_date.today.return_value = dt.date(2026, 12, 1)
        self.addCleanup(clock.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, database, "DB", database.DB)
        database.DB = str(Path(self.tmp.name) / "test.db")
        with patch.dict(
            "os.environ",
            {"ADMIN_PASSWORD": "SenhaTemporariaTeste123!"},
        ):
            database.init()
        self.c = database.db()
        self.addCleanup(self.c.close)
        # Calendário controlado: não depende da versão da biblioteca.
        mock = patch.object(
            schedule,
            "get_holidays",
            side_effect=lambda year: {
                dt.date(year, 1, 1): "Confraternização Universal",
                dt.date(year, 12, 25): "Natal",
            },
        )
        mock.start()
        self.addCleanup(mock.stop)
        for i in range(13):
            self.c.execute(
                "INSERT INTO employees "
                "(name, morning, afternoon, overnight) "
                "VALUES (?, ?, ?, ?)",
                (f"Pessoa {i}", int(i >= 3), int(i >= 3), int(i < 3)),
            )

    def generate(self, month="2027-01"):
        schedule.generate(self.c, month)
        return schedule.snapshot(self.c, month)["shifts"]

    def api_request(
        self, port, method, path, body=None, headers=None
    ):
        conn = HTTPConnection(
            "127.0.0.1",
            port,
            timeout=10,
        )

        try:
            conn.request(
                method,
                path,
                body=body,
                headers=headers or {},
            )

            response = conn.getresponse()

            return (
                response.status,
                dict(response.getheaders()),
                response.read(),
            )
        finally:
            conn.close()

    def api_test_session(self):
        token = "session-api-validation"

        user = self.c.execute(
            "SELECT id FROM users WHERE name='admin'"
        ).fetchone()

        expires = (
            dt.datetime.now(dt.timezone.utc)
            + dt.timedelta(hours=1)
        ).isoformat()

        self.c.execute(
            "INSERT INTO sessions VALUES (?, ?, ?)",
            (token, user["id"], expires),
        )

        self.c.commit()

        return {
            "Cookie": f"session={token}",
            "X-CSRF": token,
            "Content-Type": "application/json",
        }

    def test_api_invalid_json(self):
        port = self.start_test_server()

        for body in (
            "{",
            "null",
            "[]",
            "123",
            '"texto"',
            "true",
            "",
            b"\xff",
        ):
            with self.subTest(body=body):
                status, _, raw = self.api_request(
                    port,
                    "POST",
                    "/api/login",
                    body,
                    {"Content-Type": "application/json"},
                )

                self.assertEqual(status, 400)
                self.assertIn("error", json.loads(raw))

    def test_api_invalid_content_length(self):
        port = self.start_test_server()

        for length in ("-1", "abc", "0"):
            with self.subTest(length=length):
                status, _, raw = self.api_request(
                    port,
                    "POST",
                    "/api/login",
                    b"",
                    {
                        "Content-Type": "application/json",
                        "Content-Length": length,
                    },
                )

                self.assertEqual(status, 400)
                self.assertIn("error", json.loads(raw))

    def test_api_body_limit(self):
        port = self.start_test_server()

        status, _, raw = self.api_request(
            port,
            "POST",
            "/api/login",
            b"",
            {
                "Content-Type": "application/json",
                "Content-Length": "100001",
            },
        )

        self.assertEqual(status, 413)
        self.assertIn("error", json.loads(raw))

    def test_api_invalid_content_type(self):
        port = self.start_test_server()

        status, _, _ = self.api_request(
            port,
            "POST",
            "/api/login",
            "{}",
            {"Content-Type": "text/plain"},
        )

        self.assertEqual(status, 415)

    def test_api_transfer_encoding(self):
        port = self.start_test_server()

        status, _, _ = self.api_request(
            port,
            "POST",
            "/api/login",
            b"",
            {
                "Content-Type": "application/json",
                "Transfer-Encoding": "chunked",
                "Content-Length": "2",
            },
        )

        self.assertEqual(status, 400)

    def test_api_unknown_routes(self):
        headers = self.api_test_session()
        port = self.start_test_server()

        with patch("app.snapshot") as mocked:
            status, _, _ = self.api_request(
                port,
                "GET",
                "/api/inexistente",
                headers=headers,
            )

            self.assertEqual(status, 404)
            mocked.assert_not_called()

        for path in (
            "/employee",
            "/api/inexistente",
        ):
            with self.subTest(path=path):
                status, _, _ = self.api_request(
                    port,
                    "POST",
                    path,
                    "{}",
                    headers,
                )

                self.assertEqual(status, 404)

    def test_api_invalid_months(self):
        headers = self.api_test_session()
        port = self.start_test_server()

        for month in (
            "",
            "2027-00",
            "2027-13",
            "2027-1",
            "0000-01",
            "texto",
            "2027-01-01",
        ):
            with self.subTest(month=month):
                with patch("app.snapshot") as mocked:
                    status, _, raw = self.api_request(
                        port,
                        "GET",
                        f"/api/data?month={month}",
                        headers=headers,
                    )

                    self.assertEqual(status, 400)
                    self.assertIn("error", json.loads(raw))
                    mocked.assert_not_called()

    def test_api_expired_session_cleanup(self):
        user = self.c.execute(
            "SELECT id FROM users WHERE name='admin'"
        ).fetchone()

        now = dt.datetime.now(dt.timezone.utc)

        self.c.executemany(
            "INSERT INTO sessions VALUES (?, ?, ?)",
            [
                (
                    "expired-session",
                    user["id"],
                    (now - dt.timedelta(hours=1)).isoformat(),
                ),
                (
                    "valid-session",
                    user["id"],
                    (now + dt.timedelta(hours=1)).isoformat(),
                ),
            ],
        )

        port = self.start_test_server()

        status, _, _ = self.api_request(
            port,
            "GET",
            "/api/me",
            headers={"Cookie": "session=expired-session"},
        )

        self.assertEqual(status, 401)

        status, data = self.login_request(
            port,
            "admin",
            "SenhaTemporariaTeste123!",
        )

        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

        tokens = {
            row["token"]
            for row in self.c.execute(
                "SELECT token FROM sessions"
            )
        }

        self.assertNotIn("expired-session", tokens)
        self.assertIn("valid-session", tokens)
        self.assertEqual(len(tokens), 2)

    def test_api_get_database_errors(self):
        import sqlite3

        headers = self.api_test_session()
        port = self.start_test_server()

        busy = sqlite3.OperationalError("Detalhe interno")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY

        locked = sqlite3.OperationalError("Detalhe interno")
        locked.sqlite_errorcode = sqlite3.SQLITE_LOCKED

        cases = (
            (sqlite3.DatabaseError("Detalhe interno"), 500),
            (sqlite3.OperationalError("Detalhe interno"), 500),
            (busy, 503),
            (locked, 503),
        )

        for error, expected in cases:
            with self.subTest(expected=expected, error=error):
                with patch("app.snapshot", side_effect=error):
                    status, response_headers, raw = (
                        self.api_request(
                            port,
                            "GET",
                            "/api/data?month=2027-01",
                            headers=headers,
                        )
                    )

                self.assertEqual(status, expected)
                self.assertNotIn(
                    "Detalhe interno",
                    raw.decode("utf-8"),
                )

                if expected == 503:
                    self.assertEqual(
                        response_headers.get("Retry-After"),
                        "2",
                    )

    def test_api_export_releases_database(self):
        headers = self.api_test_session()
        port = self.start_test_server()

        def export_with_write(data):
            with database.connection() as writer:
                writer.execute("PRAGMA busy_timeout=100")
                writer.execute("BEGIN IMMEDIATE")
                writer.execute(
                    "UPDATE employees SET name=? WHERE id=1",
                    ("Exportacao teste",),
                )
                writer.commit()

            return export_excel(data)

        with patch(
            "app.export_excel",
            side_effect=export_with_write,
        ):
            status, response_headers, raw = self.api_request(
                port,
                "GET",
                "/api/export?month=2027-01",
                headers=headers,
            )

        self.assertEqual(status, 200)
        self.assertTrue(raw.startswith(b"PK"))

        self.assertIn(
            "escala-2027-01.xlsx",
            response_headers["Content-Disposition"],
        )

        name = self.c.execute(
            "SELECT name FROM employees WHERE id=1"
        ).fetchone()["name"]

        self.assertEqual(name, "Exportacao teste")

    def test_api_consistent_read_transaction(self):
        headers = self.api_test_session()

        self.c.execute("PRAGMA journal_mode=WAL")

        port = self.start_test_server()

        def concurrent_snapshot(c, month):
            before = c.execute(
                "SELECT name FROM employees WHERE id=1"
            ).fetchone()["name"]

            with database.connection() as writer:
                writer.execute("PRAGMA busy_timeout=1000")
                writer.execute("BEGIN IMMEDIATE")
                writer.execute(
                    "UPDATE employees SET name=? WHERE id=1",
                    ("Nome atualizado",),
                )
                writer.commit()

            after = c.execute(
                "SELECT name FROM employees WHERE id=1"
            ).fetchone()["name"]

            return {
                "before": before,
                "after": after,
            }

        with patch(
            "app.snapshot",
            side_effect=concurrent_snapshot,
        ):
            status, _, raw = self.api_request(
                port,
                "GET",
                "/api/data?month=2027-01",
                headers=headers,
            )

        self.assertEqual(status, 200)

        data = json.loads(raw)

        self.assertEqual(data["before"], "Pessoa 0")
        self.assertEqual(data["after"], data["before"])

        current = self.c.execute(
            "SELECT name FROM employees WHERE id=1"
        ).fetchone()["name"]

        self.assertEqual(current, "Nome atualizado")

    def test_security_password_verification(self):
        from security import verify_password

        password = "SenhaSeguraTeste123!"
        stored = hashpw(password)

        self.assertTrue(verify_password(password, stored))
        self.assertFalse(verify_password("incorreta", stored))

    def test_security_random_salt(self):
        password = "SenhaSeguraTeste123!"

        first = hashpw(password)
        second = hashpw(password)

        self.assertNotEqual(first, second)
        self.assertNotEqual(
            first.split(":")[0],
            second.split(":")[0],
        )

    def test_security_invalid_hash(self):
        from security import verify_password

        for stored in (
            None,
            "",
            "invalido",
            "abc:def",
            "z" * 32 + ":" + "0" * 64,
            "0" * 32 + ":" + "z" * 64,
        ):
            with self.subTest(stored=stored):
                self.assertFalse(
                    verify_password("SenhaTeste123!", stored)
                )

    def test_security_invalid_password_type(self):
        from security import verify_password

        stored = hashpw("SenhaTeste123!")

        for password in (None, 123, [], {}):
            with self.subTest(password=password):
                self.assertFalse(
                    verify_password(password, stored)
                )

                with self.assertRaises(ValueError):
                    hashpw(password)

    def test_security_expired_block_reset(self):
        username = "teste_reset"
        ip = "127.0.0.1"

        for _ in range(5):
            register_failed_login(self.c, username, ip)

        expired = (
            dt.datetime.now(dt.timezone.utc)
            - dt.timedelta(seconds=1)
        ).isoformat()

        self.c.execute(
            """
            UPDATE login_attempts
            SET blocked_until=?
            WHERE username=? AND ip=?
            """,
            (expired, username, ip),
        )

        register_failed_login(self.c, username, ip)

        row = self.c.execute(
            """
            SELECT attempts, blocked_until
            FROM login_attempts
            WHERE username=? AND ip=?
            """,
            (username, ip),
        ).fetchone()

        self.assertEqual(row["attempts"], 1)
        self.assertIsNone(row["blocked_until"])
        self.assertFalse(
            is_login_blocked(self.c, username, ip)
        )

    def test_security_active_block_preserved(self):
        username = "teste_bloqueio"
        ip = "127.0.0.1"

        for _ in range(5):
            register_failed_login(self.c, username, ip)

        before = self.c.execute(
            """
            SELECT * FROM login_attempts
            WHERE username=? AND ip=?
            """,
            (username, ip),
        ).fetchone()

        register_failed_login(self.c, username, ip)

        after = self.c.execute(
            """
            SELECT * FROM login_attempts
            WHERE username=? AND ip=?
            """,
            (username, ip),
        ).fetchone()

        self.assertEqual(dict(before), dict(after))

    def test_security_invalid_block_date(self):
        username = "teste_data"
        ip = "127.0.0.1"

        register_failed_login(self.c, username, ip)

        for value in ("invalido", "2027-01-01"):
            with self.subTest(value=value):
                self.c.execute(
                    """
                    UPDATE login_attempts
                    SET blocked_until=?
                    WHERE username=? AND ip=?
                    """,
                    (value, username, ip),
                )

                self.assertTrue(
                    is_login_blocked(self.c, username, ip)
                )

    def test_security_cleanup_old_attempts(self):
        from security import cleanup_login_attempts

        now = dt.datetime.now(dt.timezone.utc)
        old = (now - dt.timedelta(hours=25)).isoformat()

        self.c.executemany(
            """
            INSERT INTO login_attempts
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                ("antigo", "127.0.0.1", 1, None, old),
                (
                    "recente",
                    "127.0.0.1",
                    1,
                    None,
                    now.isoformat(),
                ),
                (
                    "bloqueado",
                    "127.0.0.1",
                    5,
                    (
                        now + dt.timedelta(minutes=10)
                    ).isoformat(),
                    old,
                ),
            ],
        )

        cleanup_login_attempts(self.c)

        names = {
            row["username"]
            for row in self.c.execute(
                "SELECT username FROM login_attempts"
            )
        }

        self.assertNotIn("antigo", names)
        self.assertIn("recente", names)
        self.assertIn("bloqueado", names)

    def test_security_ip_limit(self):
        from security import is_ip_blocked

        ip = "127.0.0.1"

        for i in range(29):
            register_failed_login(
                self.c,
                f"usuario_{i}",
                ip,
            )

        self.assertFalse(is_ip_blocked(self.c, ip))

        register_failed_login(self.c, "ultimo", ip)

        self.assertTrue(is_ip_blocked(self.c, ip))
        self.assertFalse(
            is_ip_blocked(self.c, "127.0.0.2")
        )

    def test_security_ip_limit_expiration(self):
        from security import is_ip_blocked

        ip = "127.0.0.1"

        for i in range(30):
            register_failed_login(
                self.c,
                f"usuario_{i}",
                ip,
            )

        self.assertTrue(is_ip_blocked(self.c, ip))

        old = (
            dt.datetime.now(dt.timezone.utc)
            - dt.timedelta(minutes=16)
        ).isoformat()

        self.c.execute(
            """
            UPDATE login_attempts
            SET updated_at=?
            WHERE ip=?
            """,
            (old, ip),
        )

        self.assertFalse(is_ip_blocked(self.c, ip))

    def test_security_api_ip_block(self):
        for i in range(30):
            register_failed_login(
                self.c,
                f"usuario_{i}",
                "127.0.0.1",
            )

        port = self.start_test_server()

        status, data = self.login_request(
            port,
            "admin",
            "SenhaTemporariaTeste123!",
        )

        self.assertEqual(status, 429)
        self.assertIn("Muitas tentativas", data["error"])

    def test_slots_and_off(self):
        rows = self.generate()
        self.assertEqual(len(rows), 20)
        for r in rows:
            d = dt.date.fromisoformat(r["day"])
            expected = (
                str(d + dt.timedelta(days=-1 if r["slot"] in (3, 4) else 1))
                if d.weekday() == 6
                else None
            )
            self.assertEqual(r["off"], expected)
            self.assertIsNotNone(r["employee"])
        for day in {r["day"] for r in rows}:
            self.assertEqual(
                len({r["employee"] for r in rows if r["day"] == day}), 4
            )

    def test_absence(self):
        self.c.execute(
            "INSERT INTO absences (employee, start, end, kind) "
            "VALUES (1, '2027-01-01', '2027-01-31', 'Férias')"
        )
        self.assertNotIn(1, [r["employee"] for r in self.generate()])

    def test_inactive(self):
        self.c.execute("UPDATE employees SET active=0 WHERE id=1")
        self.assertNotIn(1, [r["employee"] for r in self.generate()])

    def test_idempotence(self):
        self.assertEqual(self.generate(), self.generate())

    def test_lock(self):
        self.c.execute("INSERT INTO months(month,locked) VALUES('2027-01',1)")
        with self.assertRaises(ValueError):
            self.generate()

    def test_legacy(self):
        self.c.execute("""
            INSERT INTO shifts (
                day, slot, employee, name, off, hours
            )
            VALUES (
                '2027-01-03', 0, 1,
                'Antigo', '2027-01-04', '12h'
            )
            """)

        rows = self.generate()

        self.assertEqual(
            [r["slot"] for r in rows if r["day"] == "2027-01-03"],
            [0],
        )

    def test_excel(self):
        from openpyxl import load_workbook
        from io import BytesIO

        self.generate()

        data = schedule.snapshot(self.c, "2027-01")

        sheet = load_workbook(BytesIO(export_excel(data))).active

        self.assertEqual(sheet["C1"].value, "Turno")

        self.assertEqual(sheet["G1"].value, "Situação")

        self.assertEqual(sheet["G2"].value, "Estabelecimento fechado")

        self.assertEqual(sheet["J1"].value, "Justificativa")

    def test_password(self):
        p = hashpw("example")
        self.assertEqual(p, hashpw("example", p.split(":")[0]))

    def test_year(self):
        from collections import Counter

        rows = [r for m in range(1, 13) for r in self.generate(f"2027-{m:02}")]
        counts = Counter(r["employee"] for r in rows if r["employee"])
        self.assertLessEqual(
            max(counts[i] for i in range(1, 4))
            - min(counts[i] for i in range(1, 4)),
            1,
        )
        self.assertLessEqual(
            max(counts[i] for i in range(4, 14))
            - min(counts[i] for i in range(4, 14)),
            1,
        )

    def test_holiday_off_conflict(self):
        self.c.execute("""
            INSERT INTO holidays
            VALUES ('2027-01-04', 'Feriado local')
            """)

        rows = self.generate()

        sunday = [r for r in rows if r["day"] == "2027-01-03"]

        self.assertEqual(len(sunday), 4)

        for shift in sunday:
            self.assertIsNotNone(shift["employee"])

            if shift["slot"] in (2, 5):
                self.assertEqual(shift["off_status"], "pending")

                self.assertIsNone(shift["off"])

                self.assertEqual(shift["original_off"], "2027-01-04")

            else:
                self.assertEqual(shift["off_status"], "normal")

                self.assertEqual(shift["off"], "2027-01-02")

    def test_regenerate_legacy(self):
        self.c.execute("""
            INSERT INTO shifts (
                day, slot, employee, name, off, hours
            )
            VALUES (
                '2027-01-03', 0, 1,
                'Antigo', '2027-01-04', '12h'
            )
            """)

        generate_schedule(
            self.c,
            {"month": "2027-01"},
            None,
            "regenerate",
        )

        shifts = schedule.snapshot(self.c, "2027-01")["shifts"]

        self.assertEqual(len(shifts), 20)

        self.assertEqual(
            {shift["slot"] for shift in shifts},
            {2, 3, 4, 5},
        )

    def test_regenerate_locked(self):
        before = self.generate()

        self.c.execute(
            "UPDATE months SET locked=1 WHERE month=?",
            ("2027-01",),
        )

        with self.assertRaises(ValueError):
            generate_schedule(
                self.c,
                {"month": "2027-01"},
                None,
                "regenerate",
            )

        after = schedule.snapshot(self.c, "2027-01")["shifts"]

        self.assertEqual(before, after)

    def test_regenerate_preserves_other_months(self):
        january_before = self.generate("2027-01")
        february_before = self.generate("2027-02")

        with self.assertRaisesRegex(ValueError, "escalas posteriores"):
            generate_schedule(
                self.c,
                {"month": "2027-01"},
                None,
                "regenerate",
            )

        january_after = schedule.snapshot(self.c, "2027-01")["shifts"]

        february_after = schedule.snapshot(self.c, "2027-02")["shifts"]

        self.assertEqual(january_before, january_after)
        self.assertEqual(february_before, february_after)

    def employee_data(self, name, overnight=False):
        return {
            "name": name,
            "day": 1,
            "morning": int(not overnight),
            "afternoon": int(not overnight),
            "overnight": int(overnight),
        }

    def test_employee_duplicate(self):
        payload = self.employee_data("  pessoa 0  ")

        with self.assertRaisesRegex(ValueError, "ativo"):
            save_employee(self.c, payload, None, "employee")

    def test_employee_inactive_duplicate(self):
        self.c.execute("UPDATE employees SET active=0 WHERE id=1")

        payload = self.employee_data("Pessoa 0")

        with self.assertRaisesRegex(ValueError, "Reative"):
            save_employee(self.c, payload, None, "employee")

    def test_employee_valid_team(self):
        for overnight in (False, True):
            name = f"Novo funcionário {overnight}"
            payload = self.employee_data(name, overnight)

            save_employee(self.c, payload, None, "employee")

            employee = self.c.execute(
                "SELECT * FROM employees WHERE name=?",
                (name,),
            ).fetchone()

            self.assertIsNotNone(employee)

            self.assertEqual(
                (
                    employee["morning"],
                    employee["afternoon"],
                    employee["overnight"],
                ),
                (
                    int(not overnight),
                    int(not overnight),
                    int(overnight),
                ),
            )

    def test_employee_invalid_team(self):
        invalid_teams = [
            (0, 0, 0),
            (1, 0, 0),
            (0, 1, 0),
            (1, 0, 1),
            (0, 1, 1),
            (1, 1, 1),
            (2, 1, 0),
        ]

        for morning, afternoon, overnight in invalid_teams:
            with self.subTest(
                morning=morning,
                afternoon=afternoon,
                overnight=overnight,
            ):
                payload = self.employee_data("Teste inválido")

                payload.update(
                    {
                        "morning": morning,
                        "afternoon": afternoon,
                        "overnight": overnight,
                    }
                )

                with self.assertRaises(ValueError):
                    save_employee(self.c, payload, None, "employee")

    def test_employee_reactivation(self):
        self.c.execute("UPDATE employees SET active=0 WHERE id=1")

        toggle_employee(self.c, {"id": 1}, None, "deactivate")

        employee = self.c.execute(
            "SELECT active FROM employees WHERE id=1"
        ).fetchone()

        self.assertEqual(employee["active"], 1)

    def test_employee_reactivation_duplicate(self):
        self.c.execute("""
            INSERT INTO employees(
                name, active, morning, afternoon, overnight
            )
            VALUES('Pessoa 0', 0, 0, 0, 1)
            """)

        employee = self.c.execute("""
            SELECT id FROM employees
            WHERE name='Pessoa 0' AND active=0
            """).fetchone()

        with self.assertRaisesRegex(ValueError, "ativo"):
            toggle_employee(
                self.c,
                {"id": employee["id"]},
                None,
                "deactivate",
            )

    def test_employee_update(self):
        payload = self.employee_data(
            "Funcionário atualizado",
            overnight=True,
        )

        payload["id"] = 4

        save_employee(self.c, payload, None, "employee")

        employee = self.c.execute(
            "SELECT * FROM employees WHERE id=4"
        ).fetchone()

        self.assertEqual(employee["name"], "Funcionário atualizado")
        self.assertEqual(employee["morning"], 0)
        self.assertEqual(employee["afternoon"], 0)
        self.assertEqual(employee["overnight"], 1)

    def test_manual_shift(self):
        rows = self.generate()

        shift = next(
            row
            for row in rows
            if row["day"] == "2027-01-03" and row["slot"] == 3
        )

        payload = {
            "month": "2027-01",
            "day": shift["day"],
            "slot": shift["slot"],
            "employee": shift["employee"],
            "off": shift["off"],
            "hours": shift["hours"],
        }

        update_schedule(self.c, payload, None, "shift")

        updated = self.c.execute(
            """
            SELECT * FROM shifts
            WHERE day=? AND slot=?
            """,
            (shift["day"], shift["slot"]),
        ).fetchone()

        self.assertEqual(updated["employee"], shift["employee"])
        self.assertEqual(updated["off"], "2027-01-02")

    def pending_off_data(self):
        self.c.execute("""
            INSERT INTO holidays
            VALUES ('2027-01-04', 'Feriado local')
            """)

        rows = self.generate()

        shift = next(
            r for r in rows if r["day"] == "2027-01-03" and r["slot"] == 2
        )

        admin = self.c.execute(
            "SELECT * FROM users WHERE role='admin'"
        ).fetchone()

        payload = {
            "month": "2027-01",
            "day": shift["day"],
            "slot": shift["slot"],
            "off": "2027-01-05",
            "reason": "Folga original coincide com feriado.",
        }

        return shift, admin, payload

    def test_authorize_off_admin(self):
        shift, admin, payload = self.pending_off_data()

        authorize_off(self.c, payload, admin, "authorize_off")

        updated = self.c.execute(
            """
            SELECT * FROM shifts
            WHERE day=? AND slot=?
            """,
            (shift["day"], shift["slot"]),
        ).fetchone()

        self.assertEqual(updated["off_status"], "authorized")

        self.assertEqual(updated["off"], "2027-01-05")

        self.assertEqual(updated["original_off"], "2027-01-04")

        self.assertEqual(updated["authorized_by"], admin["id"])

        self.assertEqual(
            updated["authorization_reason"],
            payload["reason"],
        )

        self.assertEqual(updated["employee"], shift["employee"])

        self.assertIsNotNone(updated["authorized_at"])

    def test_authorize_off_permissions(self):
        shift, admin, payload = self.pending_off_data()

        for role in ("editor", "viewer"):
            with self.subTest(role=role):
                user = {
                    "id": admin["id"],
                    "role": role,
                }

                with self.assertRaises(ValueError):
                    authorize_off(
                        self.c,
                        payload,
                        user,
                        "authorize_off",
                    )

        updated = self.c.execute(
            """
            SELECT off_status FROM shifts
            WHERE day=? AND slot=?
            """,
            (shift["day"], shift["slot"]),
        ).fetchone()

        self.assertEqual(updated["off_status"], "pending")

    def test_authorize_off_without_reason(self):
        shift, admin, payload = self.pending_off_data()

        payload.pop("reason")

        authorize_off(self.c, payload, admin, "authorize_off")

        updated = self.c.execute(
            """
            SELECT * FROM shifts
            WHERE day=? AND slot=?
            """,
            (shift["day"], shift["slot"]),
        ).fetchone()

        self.assertEqual(updated["off_status"], "authorized")

        self.assertEqual(updated["authorization_reason"], "")

        self.assertEqual(updated["authorized_by"], admin["id"])

        self.assertEqual(updated["off"], payload["off"])

        self.assertIsNotNone(updated["authorized_at"])

    def test_authorize_off_invalid_date(self):
        _, admin, payload = self.pending_off_data()

        invalid_dates = [
            "2027-01-01",
            "2027-01-04",
            "2027-01-10",
        ]

        for invalid_date in invalid_dates:
            with self.subTest(off=invalid_date):
                payload["off"] = invalid_date

                with self.assertRaises(ValueError):
                    authorize_off(
                        self.c,
                        payload,
                        admin,
                        "authorize_off",
                    )

    def test_authorize_off_duplicate(self):
        shift, admin, payload = self.pending_off_data()

        self.c.execute(
            """
            UPDATE shifts
            SET off=?
            WHERE employee=? AND day<>?
            """,
            (
                payload["off"],
                shift["employee"],
                shift["day"],
            ),
        )

        with self.assertRaisesRegex(ValueError, "já possui folga"):
            authorize_off(self.c, payload, admin, "authorize_off")

    def test_authorize_off_absence(self):
        shift, admin, payload = self.pending_off_data()

        self.c.execute(
            """
            INSERT INTO absences (
                employee, start, end, kind
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                shift["employee"],
                payload["off"],
                payload["off"],
                "Férias",
            ),
        )

        with self.assertRaisesRegex(ValueError, "afastado"):
            authorize_off(self.c, payload, admin, "authorize_off")

    def test_authorize_off_locked(self):
        _, admin, payload = self.pending_off_data()

        self.c.execute(
            """
            UPDATE months
            SET locked=1
            WHERE month=?
            """,
            (payload["month"],),
        )

        with self.assertRaisesRegex(ValueError, "Mês bloqueado"):
            authorize_off(self.c, payload, admin, "authorize_off")

    def test_authorize_off_twice(self):
        _, admin, payload = self.pending_off_data()

        authorize_off(self.c, payload, admin, "authorize_off")

        payload["off"] = "2027-01-06"

        with self.assertRaises(ValueError):
            authorize_off(self.c, payload, admin, "authorize_off")

    def test_regenerate_authorized_off(self):
        _, admin, payload = self.pending_off_data()

        authorize_off(self.c, payload, admin, "authorize_off")

        before = schedule.snapshot(self.c, payload["month"])["shifts"]

        with self.assertRaises(ValueError):
            generate_schedule(
                self.c,
                {"month": payload["month"]},
                admin,
                "regenerate",
            )

        after = schedule.snapshot(self.c, payload["month"])["shifts"]

        self.assertEqual(before, after)

    def test_update_authorized_off(self):
        shift, admin, payload = self.pending_off_data()

        authorize_off(self.c, payload, admin, "authorize_off")

        edit_payload = {
            "month": payload["month"],
            "day": shift["day"],
            "slot": shift["slot"],
            "employee": shift["employee"],
            "off": "2027-01-06",
            "hours": shift["hours"],
        }

        with self.assertRaises(ValueError):
            update_schedule(
                self.c,
                edit_payload,
                admin,
                "shift",
            )

    def test_excel_authorized_off(self):
        from openpyxl import load_workbook
        from io import BytesIO

        _, admin, payload = self.pending_off_data()

        authorize_off(self.c, payload, admin, "authorize_off")

        data = schedule.snapshot(self.c, payload["month"])

        sheet = load_workbook(BytesIO(export_excel(data))).active

        authorized = [
            row
            for row in sheet.iter_rows(values_only=True)
            if row[6] == "Folga autorizada"
        ]

        self.assertEqual(len(authorized), 1)

        row = authorized[0]

        self.assertEqual(row[4], "04/01/2027")
        self.assertEqual(row[5], "05/01/2027")
        self.assertEqual(row[7], admin["id"])
        self.assertIsNotNone(row[8])
        self.assertEqual(row[9], payload["reason"])

    def test_closed_days(self):
        expected = {
            dt.date(2027, 1, 1): "Ano-Novo",
            dt.date(2027, 3, 28): "Páscoa",
            dt.date(2027, 12, 25): "Natal",
            dt.date(2027, 12, 31): "Réveillon",
        }

        self.assertEqual(
            schedule.get_closed_days(2027),
            expected,
        )

    def test_generate_closed_days(self):
        closed_dates = [
            "2027-01-01",
            "2027-03-28",
            "2027-12-25",
            "2027-12-31",
        ]

        rows = []

        for month_number in range(1, 13):
            rows.extend(self.generate(f"2027-{month_number:02}"))

        generated_days = {row["day"] for row in rows}

        for day in closed_dates:
            with self.subTest(day=day):
                self.assertNotIn(
                    day,
                    generated_days,
                )

    def test_manual_closed_days(self):
        closed_dates = [
            "2027-01-01",
            "2027-03-28",
            "2027-12-25",
            "2027-12-31",
        ]

        for day in closed_dates:
            with self.subTest(day=day):
                payload = {
                    "month": day[:7],
                    "day": day,
                    "slot": 2,
                    "employee": 1,
                    "off": "",
                    "hours": "00:00–06:00",
                }

                with self.assertRaises(ValueError):
                    update_schedule(
                        self.c,
                        payload,
                        None,
                        "shift",
                    )

                self.assertIsNone(
                    self.c.execute(
                        "SELECT 1 FROM shifts WHERE day=?",
                        (day,),
                    ).fetchone()
                )

    def test_excel_closed_days(self):
        from openpyxl import load_workbook
        from io import BytesIO

        self.generate("2027-12")

        data = schedule.snapshot(self.c, "2027-12")

        sheet = load_workbook(BytesIO(export_excel(data))).active

        closed = [
            row
            for row in sheet.iter_rows(values_only=True)
            if row[6] == "Estabelecimento fechado"
        ]

        self.assertEqual(len(closed), 2)

        self.assertEqual(
            closed[0][0],
            "25/12/2027 - Natal",
        )

        self.assertEqual(
            closed[1][0],
            "31/12/2027 - Réveillon",
        )

        for row in closed:
            self.assertIsNone(row[1])
            self.assertIsNone(row[2])
            self.assertIsNone(row[5])

    def requested_off_data(self):
        admin = self.c.execute(
            "SELECT * FROM users WHERE role='admin'"
        ).fetchone()

        payload = {
            "employee": 1,
            "start": "2027-01-03",
            "end": "2027-01-03",
            "kind": "Folga",
        }

        return admin, payload

    def test_requested_off_admin(self):
        admin, payload = self.requested_off_data()

        save_absence(self.c, payload, admin, "absence")

        absence = self.c.execute(
            "SELECT * FROM absences WHERE employee=1"
        ).fetchone()

        self.assertIsNotNone(absence)
        self.assertEqual(absence["kind"], "Folga")
        self.assertEqual(absence["start"], payload["start"])
        self.assertEqual(absence["end"], payload["end"])

    def test_requested_off_permissions(self):
        admin, payload = self.requested_off_data()

        for role in ("editor", "viewer"):
            with self.subTest(role=role):
                user = {
                    "id": admin["id"],
                    "role": role,
                }

                with self.assertRaisesRegex(ValueError, "administrador"):
                    save_absence(self.c, payload, user, "absence")

        self.assertIsNone(self.c.execute("SELECT 1 FROM absences").fetchone())

    def test_requested_off_cancel_admin(self):
        admin, payload = self.requested_off_data()

        save_absence(self.c, payload, admin, "absence")

        absence = self.c.execute("SELECT * FROM absences").fetchone()

        remove_absence(
            self.c,
            {"id": absence["id"]},
            admin,
            "remove_absence",
        )

        self.assertIsNone(self.c.execute("SELECT 1 FROM absences").fetchone())

    def test_requested_off_cancel_permissions(self):
        admin, payload = self.requested_off_data()

        save_absence(self.c, payload, admin, "absence")

        absence = self.c.execute("SELECT * FROM absences").fetchone()

        for role in ("editor", "viewer"):
            with self.subTest(role=role):
                user = {
                    "id": admin["id"],
                    "role": role,
                }

                with self.assertRaisesRegex(ValueError, "administrador"):
                    remove_absence(
                        self.c,
                        {"id": absence["id"]},
                        user,
                        "remove_absence",
                    )

        self.assertIsNotNone(
            self.c.execute(
                "SELECT 1 FROM absences WHERE id=?",
                (absence["id"],),
            ).fetchone()
        )

    def test_requested_off_weekday(self):
        admin, payload = self.requested_off_data()

        payload["start"] = "2027-01-04"
        payload["end"] = "2027-01-04"

        with self.assertRaisesRegex(ValueError, "domingo"):
            save_absence(self.c, payload, admin, "absence")

    def test_requested_off_closed_day(self):
        admin, payload = self.requested_off_data()

        payload["start"] = "2027-03-28"
        payload["end"] = "2027-03-28"

        with self.assertRaisesRegex(ValueError, "fechado"):
            save_absence(self.c, payload, admin, "absence")

    def test_requested_off_duplicate(self):
        admin, payload = self.requested_off_data()

        save_absence(self.c, payload, admin, "absence")

        with self.assertRaisesRegex(ValueError, "indisponibilidade"):
            save_absence(self.c, payload, admin, "absence")

        count = self.c.execute("SELECT COUNT(*) FROM absences").fetchone()[0]

        self.assertEqual(count, 1)

    def test_requested_off_multiple_days(self):
        admin, payload = self.requested_off_data()

        payload["end"] = "2027-01-10"

        with self.assertRaisesRegex(ValueError, "uma folga por domingo"):
            save_absence(self.c, payload, admin, "absence")

    def test_requested_off_manual_shift(self):
        admin, payload = self.requested_off_data()

        save_absence(self.c, payload, admin, "absence")

        shift = {
            "month": "2027-01",
            "day": "2027-01-03",
            "slot": 2,
            "employee": 1,
            "off": "2027-01-04",
            "hours": "00:00–03:00 / 03:15–06:00",
        }

        with self.assertRaisesRegex(ValueError, "folga autorizada"):
            update_schedule(self.c, shift, admin, "shift")

        self.assertIsNone(
            self.c.execute(
                "SELECT 1 FROM shifts WHERE day=?",
                (shift["day"],),
            ).fetchone()
        )

    def test_requested_off_generation(self):
        admin, payload = self.requested_off_data()

        save_absence(self.c, payload, admin, "absence")

        rows = self.generate()

        sunday = [row for row in rows if row["day"] == payload["start"]]

        self.assertEqual(len(sunday), 4)

        for shift in sunday:
            self.assertIsNotNone(shift["employee"])

            self.assertNotEqual(
                shift["employee"],
                payload["employee"],
            )

    def test_rotation_overnight(self):
        rows = self.generate("2027-01")

        employees = [row["employee"] for row in rows if row["slot"] == 2]

        self.assertEqual(
            employees,
            [1, 2, 3, 1, 2],
        )

    def test_rotation_day_team(self):
        from collections import Counter

        rows = self.generate("2027-01")

        employees = [
            row["employee"] for row in rows if row["slot"] in (3, 4, 5)
        ]

        counts = Counter(employees)

        self.assertEqual(
            set(counts),
            set(range(4, 14)),
        )

        self.assertLessEqual(
            max(counts.values()) - min(counts.values()),
            1,
        )

    def test_rotation_between_months(self):
        january = self.generate("2027-01")
        february = self.generate("2027-02")

        employees = [
            row["employee"] for row in january + february if row["slot"] == 2
        ]

        expected = [(i % 3) + 1 for i in range(len(employees))]

        self.assertEqual(employees, expected)

    def test_rotation_between_years(self):
        december = self.generate("2026-12")
        january = self.generate("2027-01")

        employees = [
            row["employee"] for row in december + january if row["slot"] == 2
        ]

        expected = [(i % 3) + 1 for i in range(len(employees))]

        self.assertEqual(employees, expected)

    def test_rotation_holiday(self):
        self.c.execute(
            """
            INSERT INTO holidays (day, name)
            VALUES (?, ?)
            """,
            ("2027-01-06", "Feriado local"),
        )

        rows = self.generate("2027-01")

        overnight = [
            (row["day"], row["employee"]) for row in rows if row["slot"] == 2
        ]

        self.assertEqual(
            overnight[:4],
            [
                ("2027-01-03", 1),
                ("2027-01-06", 2),
                ("2027-01-10", 3),
                ("2027-01-17", 1),
            ],
        )

    def test_rotation_closed_days(self):
        rows = self.generate("2026-12")

        overnight = [
            (row["day"], row["employee"]) for row in rows if row["slot"] == 2
        ]

        self.assertEqual(
            overnight,
            [
                ("2026-12-06", 1),
                ("2026-12-13", 2),
                ("2026-12-20", 3),
                ("2026-12-27", 1),
            ],
        )

    def test_rotation_unavailable_employee(self):
        self.c.execute(
            """
            INSERT INTO absences (
                employee, start, end, kind
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                2,
                "2027-01-10",
                "2027-01-10",
                "Férias",
            ),
        )

        rows = self.generate("2027-01")

        overnight = [
            (row["day"], row["employee"]) for row in rows if row["slot"] == 2
        ]

        self.assertEqual(
            overnight[:4],
            [
                ("2027-01-03", 1),
                ("2027-01-10", 3),
                ("2027-01-17", 2),
                ("2027-01-24", 1),
            ],
        )

    def test_generation_skip_month(self):
        self.generate("2027-01")

        with self.assertRaisesRegex(ValueError, "2027-02"):
            self.generate("2027-03")

        self.assertEqual(
            schedule.snapshot(self.c, "2027-03")["shifts"],
            [],
        )

    def test_generation_before_history(self):
        before = self.generate("2027-02")

        with self.assertRaisesRegex(ValueError, "início do histórico"):
            self.generate("2027-01")

        after = schedule.snapshot(self.c, "2027-02")["shifts"]

        self.assertEqual(before, after)

    def test_generation_next_month(self):
        self.generate("2027-01")

        rows = self.generate("2027-02")

        self.assertEqual(len(rows), 16)

        self.assertTrue(all(row["employee"] for row in rows))

    def test_regenerate_last_month(self):
        january = self.generate("2027-01")
        february = self.generate("2027-02")

        generate_schedule(
            self.c,
            {"month": "2027-02"},
            None,
            "regenerate",
        )

        self.assertEqual(
            january,
            schedule.snapshot(self.c, "2027-01")["shifts"],
        )

        self.assertEqual(
            february,
            schedule.snapshot(self.c, "2027-02")["shifts"],
        )

    def test_manual_shift_skip_month(self):
        self.generate("2027-01")

        payload = {
            "month": "2027-03",
            "day": "2027-03-07",
            "slot": 2,
            "employee": 1,
            "off": "2027-03-08",
            "hours": "00:00–03:00 / 03:15–06:00",
        }

        with self.assertRaisesRegex(ValueError, "2027-02"):
            update_schedule(self.c, payload, None, "shift")

        self.assertEqual(
            schedule.snapshot(self.c, "2027-03")["shifts"],
            [],
        )

    def test_generation_preserves_history(self):
        january = self.generate("2027-01")
        february = self.generate("2027-02")

        with self.assertRaisesRegex(ValueError, "escalas posteriores"):
            self.generate("2027-01")

        self.assertEqual(
            january,
            schedule.snapshot(self.c, "2027-01")["shifts"],
        )

        self.assertEqual(
            february,
            schedule.snapshot(self.c, "2027-02")["shifts"],
        )

    def test_login_first_failure(self):
        username = "usuario_teste"
        ip = "127.0.0.1"

        register_failed_login(self.c, username, ip)

        attempt = self.c.execute(
            """
            SELECT attempts, blocked_until
            FROM login_attempts
            WHERE username = ? AND ip = ?
            """,
            (username, ip),
        ).fetchone()

        self.assertIsNotNone(attempt)
        self.assertEqual(attempt["attempts"], 1)
        self.assertIsNone(attempt["blocked_until"])

        self.assertFalse(is_login_blocked(self.c, username, ip))

    def test_login_four_attempts(self):
        username = "usuario_teste"
        ip = "127.0.0.1"

        for _ in range(4):
            register_failed_login(self.c, username, ip)

        attempt = self.c.execute(
            """
            SELECT attempts, blocked_until
            FROM login_attempts
            WHERE username = ? AND ip = ?
            """,
            (username, ip),
        ).fetchone()

        self.assertEqual(attempt["attempts"], 4)
        self.assertIsNone(attempt["blocked_until"])

        self.assertFalse(is_login_blocked(self.c, username, ip))

    def test_login_block(self):
        username = "usuario_teste"
        ip = "127.0.0.1"

        for _ in range(5):
            register_failed_login(self.c, username, ip)

        attempt = self.c.execute(
            """
            SELECT attempts, blocked_until
            FROM login_attempts
            WHERE username = ? AND ip = ?
            """,
            (username, ip),
        ).fetchone()

        self.assertEqual(attempt["attempts"], 5)
        self.assertIsNotNone(attempt["blocked_until"])

        self.assertTrue(is_login_blocked(self.c, username, ip))

    def test_login_block_expiration(self):
        username = "usuario_teste"
        ip = "127.0.0.1"

        for _ in range(5):
            register_failed_login(self.c, username, ip)

        self.assertTrue(is_login_blocked(self.c, username, ip))

        expired = (
            dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
        ).isoformat()

        self.c.execute(
            """
            UPDATE login_attempts
            SET blocked_until = ?
            WHERE username = ? AND ip = ?
            """,
            (expired, username, ip),
        )

        self.assertFalse(is_login_blocked(self.c, username, ip))

    def test_login_clear_attempts(self):
        username = "usuario_teste"
        ip = "127.0.0.1"

        for _ in range(3):
            register_failed_login(self.c, username, ip)

        clear_login_attempts(self.c, username, ip)

        attempt = self.c.execute(
            """
            SELECT attempts
            FROM login_attempts
            WHERE username = ? AND ip = ?
            """,
            (username, ip),
        ).fetchone()

        self.assertIsNone(attempt)

        self.assertFalse(is_login_blocked(self.c, username, ip))

    def test_login_different_users(self):
        username = "usuario_teste"
        other_username = "outro_usuario"
        ip = "127.0.0.1"

        for _ in range(5):
            register_failed_login(self.c, username, ip)

        self.assertTrue(is_login_blocked(self.c, username, ip))

        self.assertFalse(is_login_blocked(self.c, other_username, ip))

    def test_login_different_ips(self):
        username = "usuario_teste"
        ip = "127.0.0.1"
        other_ip = "127.0.0.2"

        for _ in range(5):
            register_failed_login(self.c, username, ip)

        self.assertTrue(is_login_blocked(self.c, username, ip))

        self.assertFalse(is_login_blocked(self.c, username, other_ip))

    def test_login_persistence(self):
        username = "usuario_teste"
        ip = "127.0.0.1"

        for _ in range(5):
            register_failed_login(self.c, username, ip)

        self.c.commit()

        with database.connection() as new_connection:
            self.assertTrue(is_login_blocked(new_connection, username, ip))

            attempt = new_connection.execute(
                """
                SELECT attempts
                FROM login_attempts
                WHERE username = ? AND ip = ?
                """,
                (username, ip),
            ).fetchone()

            self.assertEqual(attempt["attempts"], 5)

    def test_login_concurrent_attempts(self):
        from concurrent.futures import ThreadPoolExecutor

        username = "usuario_teste"
        ip = "127.0.0.1"

        self.c.commit()

        def attempt_login():
            with database.connection() as c:
                register_failed_login(c, username, ip)

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(attempt_login) for _ in range(5)]

            for future in futures:
                future.result()

        attempt = self.c.execute(
            """
            SELECT attempts, blocked_until
            FROM login_attempts
            WHERE username = ? AND ip = ?
            """,
            (username, ip),
        ).fetchone()

        self.assertEqual(attempt["attempts"], 5)
        self.assertIsNotNone(attempt["blocked_until"])

        self.assertTrue(is_login_blocked(self.c, username, ip))

    def start_test_server(self):
        self.c.commit()

        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            Handler,
        )

        thread = threading.Thread(
            target=server.serve_forever,
            daemon=True,
        )

        thread.start()

        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        return server.server_address[1]

    def login_request(self, port, username, password):
        connection = HTTPConnection(
            "127.0.0.1",
            port,
            timeout=10,
        )

        try:
            payload = json.dumps(
                {
                    "name": username,
                    "password": password,
                }
            )

            connection.request(
                "POST",
                "/api/login",
                body=payload,
                headers={
                    "Content-Type": "application/json",
                },
            )

            response = connection.getresponse()

            return (
                response.status,
                json.loads(response.read()),
            )

        finally:
            connection.close()

    def test_api_login_success(self):
        password = "SenhaTeste123!"

        self.c.execute(
            "UPDATE users SET password=? WHERE name=?",
            (hashpw(password), "admin"),
        )

        port = self.start_test_server()

        status, data = self.login_request(port, "admin", password)

        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

    def test_api_login_invalid_password(self):
        password = "SenhaTeste123!"

        self.c.execute(
            "UPDATE users SET password=? WHERE name=?",
            (hashpw(password), "admin"),
        )

        port = self.start_test_server()

        status, data = self.login_request(port, "admin", "senha_incorreta")

        self.assertEqual(status, 401)

        self.assertEqual(data["error"], "Credenciais inválidas")

    def test_api_login_block(self):
        password = "SenhaTeste123!"

        self.c.execute(
            "UPDATE users SET password=? WHERE name=?",
            (hashpw(password), "admin"),
        )

        port = self.start_test_server()

        for _ in range(5):
            status, data = self.login_request(port, "admin", "senha_incorreta")

            self.assertEqual(status, 401)

        status, data = self.login_request(port, "admin", password)

        self.assertEqual(status, 429)

        self.assertIn("Muitas tentativas", data["error"])

    def test_api_login_concurrent_attempts(self):
        from concurrent.futures import ThreadPoolExecutor

        password = "SenhaTeste123!"

        self.c.execute(
            "UPDATE users SET password=? WHERE name=?",
            (hashpw(password), "admin"),
        )

        port = self.start_test_server()

        def attempt_login():
            status, _ = self.login_request(port, "admin", "senha_incorreta")

            return status

        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [executor.submit(attempt_login) for _ in range(8)]

            statuses = [future.result() for future in futures]

        self.assertEqual(statuses.count(401), 5)
        self.assertEqual(statuses.count(429), 3)

    def test_api_login_invalid_credentials(self):
        port = self.start_test_server()

        invalid_credentials = [
            ("", "senha"),
            ("admin", ""),
            (None, "senha"),
            ("admin", None),
            (123, "senha"),
            ("admin", 123),
            ("   ", "senha"),
        ]

        for username, password in invalid_credentials:
            with self.subTest(
                username=username,
                password=password,
            ):
                status, data = self.login_request(port, username, password)

                self.assertEqual(status, 400)

                self.assertEqual(
                    data["error"],
                    "Credenciais inválidas",
                )

    def test_generation_insufficient_employees(self):
        self.c.execute(
            "UPDATE employees SET active=0 WHERE overnight=1"
        )

        with self.assertRaises(ValueError):
            self.generate("2027-01")

    def test_generation_partial_day(self):
        self.generate("2027-01")

        self.c.execute(
            "DELETE FROM shifts WHERE day=? AND slot=?",
            ("2027-01-31", 5),
        )

        shifts = self.generate("2027-01")

        self.assertEqual(len(shifts), 20)
        self.assertTrue(all(r["employee"] for r in shifts))

    def test_generation_atomic_failure(self):
        self.c.execute(
            """
            INSERT INTO absences (employee, start, end, kind)
            SELECT id, '2027-01-10', '2027-01-10', 'Férias'
            FROM employees
            WHERE overnight=1
            """
        )

        with self.assertRaises(ValueError):
            self.generate("2027-01")

        count = self.c.execute(
            "SELECT COUNT(*) FROM shifts"
        ).fetchone()[0]

        self.assertEqual(count, 0)

    def test_regenerate_preserves_past_days(self):
        before = self.generate("2026-12")

        with patch.object(
            schedule.dt, "date", wraps=dt.date
        ) as mock_date:
            mock_date.today.return_value = dt.date(2026, 12, 14)

            self.c.execute(
                "UPDATE shifts SET name=? WHERE day=?",
                ("Registro histórico", "2026-12-06"),
            )

            generate_schedule(
                self.c,
                {"month": "2026-12"},
                None,
                "regenerate",
            )

        after = schedule.snapshot(self.c, "2026-12")["shifts"]

        self.assertEqual(len(before), len(after))

        historical = [
            row for row in after
            if row["day"] == "2026-12-06"
        ]

        self.assertTrue(historical)
        self.assertTrue(
            all(row["name"] == "Registro histórico"
                for row in historical)
        )

    def test_manual_past_day(self):
        self.generate("2026-12")

        with patch.object(
            schedule.dt, "date", wraps=dt.date
        ) as mock_date:
            mock_date.today.return_value = dt.date(2026, 12, 14)

            with self.assertRaisesRegex(
                ValueError, "não podem ser alteradas"
            ):
                update_schedule(
                    self.c,
                    {
                        "month": "2026-12",
                        "day": "2026-12-06",
                        "slot": 2,
                        "employee": 1,
                        "off": "2026-12-07",
                        "hours": "",
                    },
                    None,
                    "shift",
                )

    def test_generation_skips_past_days(self):
        with patch.object(
            schedule.dt, "date", wraps=dt.date
        ) as mock_date:
            mock_date.today.return_value = dt.date(2026, 12, 14)

            shifts = self.generate("2026-12")

        self.assertEqual(len(shifts), 8)
        self.assertTrue(
            all(r["day"] > "2026-12-14" for r in shifts)
        )

    def test_regenerate_atomic_failure(self):
        before = self.generate("2027-01")

        self.c.execute(
            "UPDATE employees SET active=0 WHERE overnight=1"
        )

        with self.assertRaises(ValueError):
            generate_schedule(
                self.c,
                {"month": "2027-01"},
                None,
                "regenerate",
            )

        after = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        self.assertEqual(before, after)

    def test_generation_empty_shift(self):
        self.generate("2027-01")

        self.c.execute(
            """
            UPDATE shifts
            SET employee=NULL, name='', off=NULL
            WHERE day=? AND slot=?
            """,
            ("2027-01-31", 5),
        )

        shifts = self.generate("2027-01")

        self.assertEqual(len(shifts), 20)
        self.assertTrue(
            all(r["employee"] for r in shifts)
        )

    def test_empty_shift_preserves_existing(self):
        self.generate("2027-01")

        self.c.execute(
            """
            UPDATE shifts
            SET employee=NULL, name='', off=NULL
            WHERE day=? AND slot=?
            """,
            ("2027-01-31", 5),
        )

        before = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        after = self.generate("2027-01")

        self.assertEqual(len(after), 20)

        for old, new in zip(before, after):
            if old["employee"] is not None:
                self.assertEqual(old, new)
            else:
                self.assertIsNotNone(new["employee"])

    def test_empty_shift_preserves_authorized_off(self):
        self.generate("2027-01")

        self.c.execute(
            """
            UPDATE shifts
            SET off_status='authorized',
                authorized_by=1,
                authorized_at='2026-12-14T10:00:00',
                authorization_reason='Teste de preservação'
            WHERE day=? AND slot=?
            """,
            ("2027-01-31", 2),
        )

        self.c.execute(
            """
            UPDATE shifts
            SET employee=NULL, name='', off=NULL
            WHERE day=? AND slot=?
            """,
            ("2027-01-31", 5),
        )

        before = dict(self.c.execute(
            "SELECT * FROM shifts WHERE day=? AND slot=?",
            ("2027-01-31", 2),
        ).fetchone())

        shifts = self.generate("2027-01")

        after = dict(self.c.execute(
            "SELECT * FROM shifts WHERE day=? AND slot=?",
            ("2027-01-31", 2),
        ).fetchone())

        self.assertEqual(before, after)
        self.assertEqual(len(shifts), 20)
        self.assertTrue(
            all(r["employee"] for r in shifts)
        )

    def test_regenerate_preserves_current_day(self):
        self.generate("2027-01")

        self.c.execute(
            "UPDATE shifts SET name=? WHERE day=?",
            ("Registro protegido", "2027-01-10"),
        )

        before = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        with patch.object(
            schedule.dt, "date", wraps=dt.date
        ) as mock_date:
            mock_date.today.return_value = dt.date(2027, 1, 10)

            generate_schedule(
                self.c,
                {"month": "2027-01"},
                None,
                "regenerate",
            )

        after = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        self.assertEqual(len(before), len(after))

        self.assertEqual(
            [r for r in before if r["day"] <= "2027-01-10"],
            [r for r in after if r["day"] <= "2027-01-10"],
        )

    def test_authorize_off_past_date(self):
        with patch.object(
            schedule.dt, "date", wraps=dt.date
        ) as mock_date:
            mock_date.today.return_value = dt.date(2027, 1, 10)

            for off in ("2027-01-08", "2027-01-10"):
                with self.subTest(off=off):
                    with self.assertRaisesRegex(
                        ValueError, "data futura"
                    ):
                        authorize_off(
                            self.c,
                            {
                                "month": "2027-01",
                                "day": "2027-01-03",
                                "slot": 2,
                                "off": off,
                            },
                            {"id": 1, "role": "admin"},
                            "authorize_off",
                        )

    def test_rotation_morning_afternoon_balance(self):
        for month_number in range(1, 13):
            self.generate(f"2027-{month_number:02d}")

        distribution = self.c.execute(
            """
            SELECT e.id,
                SUM(CASE WHEN s.slot IN (3, 4)
                    THEN 1 ELSE 0 END) AS morning,
                SUM(CASE WHEN s.slot = 5
                    THEN 1 ELSE 0 END) AS afternoon
            FROM employees e
            LEFT JOIN shifts s ON s.employee = e.id
            WHERE e.active = 1
            AND e.overnight = 0
            GROUP BY e.id
            ORDER BY e.id
            """
        ).fetchall()

        for row in distribution:
            print(dict(row))

        for row in distribution:
            with self.subTest(employee=row["id"]):
                self.assertGreater(row["morning"], 0)
                self.assertGreater(row["afternoon"], 0)

                self.assertLessEqual(
                    abs(row["morning"] - 2 * row["afternoon"]),
                    3,
                )

    def test_deactivate_employee_with_future_shift(self):
        shifts = self.generate("2027-01")
        employee_id = next(
            r["employee"] for r in shifts
            if r["day"] == "2027-01-31"
        )

        with self.assertRaisesRegex(
            ValueError, "escalas futuras"
        ):
            toggle_employee(
                self.c,
                {"id": employee_id},
                None,
                "deactivate",
            )

        employee = self.c.execute(
            "SELECT active FROM employees WHERE id=?",
            (employee_id,),
        ).fetchone()

        self.assertEqual(employee["active"], 1)

    def test_deactivate_employee_without_future_shift(self):
        toggle_employee(
            self.c,
            {"id": 1},
            None,
            "deactivate",
        )

        employee = self.c.execute(
            "SELECT active FROM employees WHERE id=?",
            (1,),
        ).fetchone()

        self.assertEqual(employee["active"], 0)

    def test_deactivate_employee_with_current_shift(self):
        shifts = self.generate("2027-01")

        employee_id = next(
            r["employee"] for r in shifts
            if r["day"] == "2027-01-31"
        )

        with patch.object(
            schedule.dt, "date", wraps=dt.date
        ) as mock_date:
            mock_date.today.return_value = dt.date(2027, 1, 31)

            with self.assertRaisesRegex(
                ValueError, "escalas futuras"
            ):
                toggle_employee(
                    self.c,
                    {"id": employee_id},
                    None,
                    "deactivate",
                )

        employee = self.c.execute(
            "SELECT active FROM employees WHERE id=?",
            (employee_id,),
        ).fetchone()

        self.assertEqual(employee["active"], 1)

    def test_deactivate_employee_with_past_shifts(self):
        before = self.generate("2027-01")
        employee_id = before[0]["employee"]

        with patch.object(
            schedule.dt, "date", wraps=dt.date
        ) as mock_date:
            mock_date.today.return_value = dt.date(2027, 2, 1)

            toggle_employee(
                self.c,
                {"id": employee_id},
                None,
                "deactivate",
            )

        employee = self.c.execute(
            "SELECT active FROM employees WHERE id=?",
            (employee_id,),
        ).fetchone()

        after = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        self.assertEqual(employee["active"], 0)
        self.assertEqual(before, after)

    def test_employee_team_change_with_future_shift(self):
        self.generate("2027-01")

        before = dict(self.c.execute(
            "SELECT * FROM employees WHERE id=?",
            (1,),
        ).fetchone())

        with self.assertRaisesRegex(
            ValueError, "escalas incompatíveis"
        ):
            save_employee(
                self.c,
                {
                    "id": 1,
                    "name": before["name"],
                    "day": before["day"],
                    "morning": 1,
                    "afternoon": 1,
                    "overnight": 0,
                },
                None,
                "employee",
            )

        after = dict(self.c.execute(
            "SELECT * FROM employees WHERE id=?",
            (1,),
        ).fetchone())

        self.assertEqual(before, after)

    def test_employee_team_change_without_future_shift(self):
        before = dict(self.c.execute(
            "SELECT * FROM employees WHERE id=?",
            (1,),
        ).fetchone())

        save_employee(
            self.c,
            {
                "id": 1,
                "name": before["name"],
                "day": before["day"],
                "morning": 1,
                "afternoon": 1,
                "overnight": 0,
            },
            None,
            "employee",
        )

        after = self.c.execute(
            "SELECT * FROM employees WHERE id=?",
            (1,),
        ).fetchone()

        self.assertEqual(after["morning"], 1)
        self.assertEqual(after["afternoon"], 1)
        self.assertEqual(after["overnight"], 0)

    def test_employee_update_nonexistent(self):
        with self.assertRaisesRegex(
            ValueError, "Funcionário não encontrado"
        ):
            save_employee(
                self.c,
                {
                    "id": 99999,
                    "name": "Funcionário inexistente",
                    "day": 1,
                    "morning": 1,
                    "afternoon": 1,
                    "overnight": 0,
                },
                None,
                "employee",
            )

    def test_employee_team_change_current_shift(self):
        shifts = self.generate("2027-01")

        employee_id = next(
            r["employee"] for r in shifts
            if r["day"] == "2027-01-31"
            and r["slot"] == 2
        )

        employee = self.c.execute(
            "SELECT * FROM employees WHERE id=?",
            (employee_id,),
        ).fetchone()

        with patch.object(
            schedule.dt, "date", wraps=dt.date
        ) as mock_date:
            mock_date.today.return_value = dt.date(2027, 1, 31)

            with self.assertRaisesRegex(
                ValueError, "escalas incompatíveis"
            ):
                save_employee(
                    self.c,
                    {
                        "id": employee_id,
                        "name": employee["name"],
                        "day": employee["day"],
                        "morning": 1,
                        "afternoon": 1,
                        "overnight": 0,
                    },
                    None,
                    "employee",
                )

    def test_employee_team_change_preserves_history(self):
        before = self.generate("2027-01")

        employee = self.c.execute(
            "SELECT * FROM employees WHERE id=?",
            (1,),
        ).fetchone()

        with patch.object(
            schedule.dt, "date", wraps=dt.date
        ) as mock_date:
            mock_date.today.return_value = dt.date(2027, 2, 1)

            save_employee(
                self.c,
                {
                    "id": 1,
                    "name": employee["name"],
                    "day": employee["day"],
                    "morning": 1,
                    "afternoon": 1,
                    "overnight": 0,
                },
                None,
                "employee",
            )

        after = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        updated = self.c.execute(
            "SELECT * FROM employees WHERE id=?",
            (1,),
        ).fetchone()

        self.assertEqual(before, after)
        self.assertEqual(updated["morning"], 1)
        self.assertEqual(updated["afternoon"], 1)
        self.assertEqual(updated["overnight"], 0)

    def test_absence_conflicts_with_existing_shift(self):
        shifts = self.generate("2027-01")

        shift = next(
            r for r in shifts
            if r["day"] == "2027-01-03"
        )

        for kind in ("Férias", "Afastamento", "Folga"):
            with self.subTest(kind=kind):
                self.c.execute("SAVEPOINT absence_test")

                try:
                    with self.assertRaisesRegex(
                        ValueError, "já está escalado"
                    ):
                        save_absence(
                            self.c,
                            {
                                "employee": shift["employee"],
                                "start": shift["day"],
                                "end": shift["day"],
                                "kind": kind,
                            },
                            {"id": 1, "role": "admin"},
                            "absence",
                        )
                finally:
                    self.c.execute(
                        "ROLLBACK TO SAVEPOINT absence_test"
                    )
                    self.c.execute(
                        "RELEASE SAVEPOINT absence_test"
                    )

    def test_absence_period_conflicts_with_shift(self):
        shifts = self.generate("2027-01")

        shift = next(
            r for r in shifts
            if r["day"] == "2027-01-10"
        )

        with self.assertRaisesRegex(
            ValueError, "já está escalado"
        ):
            save_absence(
                self.c,
                {
                    "employee": shift["employee"],
                    "start": "2027-01-08",
                    "end": "2027-01-12",
                    "kind": "Férias",
                },
                {"id": 1, "role": "admin"},
                "absence",
            )

        count = self.c.execute(
            "SELECT COUNT(*) FROM absences"
        ).fetchone()[0]

        self.assertEqual(count, 0)

    def test_absence_without_shift_conflict(self):
        before = self.generate("2027-01")

        save_absence(
            self.c,
            {
                "employee": 1,
                "start": "2027-01-05",
                "end": "2027-01-07",
                "kind": "Férias",
            },
            {"id": 1, "role": "admin"},
            "absence",
        )

        absence = self.c.execute(
            "SELECT * FROM absences WHERE employee=?",
            (1,),
        ).fetchone()

        after = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        self.assertIsNotNone(absence)
        self.assertEqual(absence["kind"], "Férias")
        self.assertEqual(before, after)

    def test_absence_conflicts_with_compensatory_off(self):
        shifts = self.generate("2027-01")

        shift = next(
            r for r in shifts
            if r["off_status"] == "normal"
            and r["off"]
        )

        with self.assertRaisesRegex(
            ValueError, "folga compensatória"
        ):
            save_absence(
                self.c,
                {
                    "employee": shift["employee"],
                    "start": shift["off"],
                    "end": shift["off"],
                    "kind": "Férias",
                },
                {"id": 1, "role": "admin"},
                "absence",
            )

    def test_generation_off_conflicts_with_absence(self):
        save_absence(
            self.c,
            {
                "employee": 1,
                "start": "2027-01-04",
                "end": "2027-01-04",
                "kind": "Férias",
            },
            {"id": 1, "role": "admin"},
            "absence",
        )

        shifts = self.generate("2027-01")

        conflicts = [
            r for r in shifts
            if r["employee"] == 1
            and r["off"] == "2027-01-04"
        ]

        self.assertEqual(conflicts, [])
        self.assertEqual(len(shifts), 20)

    def test_manual_off_conflicts_with_absence(self):
        self.generate("2027-01")

        save_absence(
            self.c,
            {
                "employee": 2,
                "start": "2027-01-04",
                "end": "2027-01-04",
                "kind": "Férias",
            },
            {"id": 1, "role": "admin"},
            "absence",
        )

        before = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        with self.assertRaisesRegex(
            ValueError, "folga compensatória"
        ):
            update_schedule(
                self.c,
                {
                    "month": "2027-01",
                    "day": "2027-01-03",
                    "slot": 2,
                    "employee": 2,
                    "off": "2027-01-04",
                    "hours": "00:00–03:00 / 03:15–06:00",
                },
                {"id": 1, "role": "admin"},
                "shift",
            )

        after = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        self.assertEqual(before, after)

    def test_generation_all_off_dates_unavailable(self):
        for employee_id in (1, 2, 3):
            save_absence(
                self.c,
                {
                    "employee": employee_id,
                    "start": "2027-01-11",
                    "end": "2027-01-11",
                    "kind": "Férias",
                },
                {"id": 1, "role": "admin"},
                "absence",
            )

        with self.assertRaisesRegex(
            ValueError, "Funcionários insuficientes"
        ):
            self.generate("2027-01")

        shifts = schedule.snapshot(
            self.c, "2027-01"
        )["shifts"]

        self.assertEqual(shifts, [])

    def test_holiday_in_locked_month(self):
        self.generate("2027-01")

        self.c.execute(
            "UPDATE months SET locked=1 WHERE month=?",
            ("2027-01",),
        )

        with self.assertRaisesRegex(
            ValueError, "bloqueado"
        ):
            save_holiday(
                self.c,
                {
                    "day": "2027-01-12",
                    "name": "Feriado de teste",
                },
                {"id": 1, "role": "admin"},
                "holiday",
            )

        holiday = self.c.execute(
            "SELECT 1 FROM holidays WHERE day=?",
            ("2027-01-12",),
        ).fetchone()

        self.assertIsNone(holiday)

    def test_remove_holiday_in_locked_month(self):
        user = {"id": 1, "role": "admin"}

        save_holiday(
            self.c,
            {
                "day": "2027-01-12",
                "name": "Feriado de teste",
            },
            user,
            "holiday",
        )

        self.c.execute(
            "INSERT INTO months(month, locked) VALUES(?, ?)",
            ("2027-01", 1),
        )

        with self.assertRaisesRegex(
            ValueError, "bloqueado"
        ):
            remove_holiday(
                self.c,
                {"day": "2027-01-12"},
                user,
                "remove_holiday",
            )

        holiday = self.c.execute(
            "SELECT name FROM holidays WHERE day=?",
            ("2027-01-12",),
        ).fetchone()

        self.assertIsNotNone(holiday)
        self.assertEqual(
            holiday["name"], "Feriado de teste"
        )

    def test_save_historical_holiday(self):
        for day in ("2026-11-30", "2026-12-01"):
            with self.subTest(day=day):
                with self.assertRaisesRegex(
                    ValueError, "anteriores"
                ):
                    save_holiday(
                        self.c,
                        {"day": day, "name": "Teste"},
                        {"id": 1, "role": "admin"},
                        "holiday",
                    )

                self.assertIsNone(
                    self.c.execute(
                        "SELECT 1 FROM holidays WHERE day=?",
                        (day,),
                    ).fetchone()
                )

    def test_remove_historical_holiday(self):
        day = "2026-11-30"

        self.c.execute(
            "INSERT INTO holidays VALUES (?, ?)",
            (day, "Feriado histórico"),
        )

        with self.assertRaisesRegex(
            ValueError, "anteriores"
        ):
            remove_holiday(
                self.c,
                {"day": day},
                {"id": 1, "role": "admin"},
                "remove_holiday",
            )

        self.assertIsNotNone(
            self.c.execute(
                "SELECT 1 FROM holidays WHERE day=?",
                (day,),
            ).fetchone()
        )

    def test_holiday_in_generated_month(self):
        self.generate("2027-01")
        before = self.c.execute(
            "SELECT * FROM shifts ORDER BY day, slot"
        ).fetchall()

        with self.assertRaisesRegex(
            ValueError, "escalas"
        ):
            save_holiday(
                self.c,
                {
                    "day": "2027-01-12",
                    "name": "Teste",
                },
                {"id": 1, "role": "admin"},
                "holiday",
            )

        after = self.c.execute(
            "SELECT * FROM shifts ORDER BY day, slot"
        ).fetchall()

        self.assertEqual(before, after)
        self.assertIsNone(
            self.c.execute(
                "SELECT 1 FROM holidays WHERE day=?",
                ("2027-01-12",),
            ).fetchone()
        )

    def test_holiday_unlocked_month(self):
        user = {"id": 1, "role": "admin"}
        day = "2027-02-09"

        save_holiday(
            self.c,
            {"day": day, "name": "Carnaval"},
            user,
            "holiday",
        )

        self.assertIsNotNone(
            self.c.execute(
                "SELECT 1 FROM holidays WHERE day=?",
                (day,),
            ).fetchone()
        )

        remove_holiday(
            self.c,
            {"day": day},
            user,
            "remove_holiday",
        )

        self.assertIsNone(
            self.c.execute(
                "SELECT 1 FROM holidays WHERE day=?",
                (day,),
            ).fetchone()
        )

    def test_database_duplicate_employee_day(self):
        self.c.execute(
            """
            INSERT INTO shifts(day, slot, employee)
            VALUES (?, ?, ?)
            """,
            ("2027-01-03", 3, 4),
        )

        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute(
                """
                INSERT INTO shifts(day, slot, employee)
                VALUES (?, ?, ?)
                """,
                ("2027-01-03", 4, 4),
            )

    def test_database_duplicate_compensatory_off(self):
        self.c.execute(
            """
            INSERT INTO shifts(day, slot, employee, off)
            VALUES (?, ?, ?, ?)
            """,
            ("2027-01-03", 3, 4, "2027-01-02"),
        )

        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute(
                """
                INSERT INTO shifts(day, slot, employee, off)
                VALUES (?, ?, ?, ?)
                """,
                ("2027-01-10", 3, 4, "2027-01-02"),
            )

    def test_database_allows_empty_shifts(self):
        for slot in (3, 4, 5):
            self.c.execute(
                """
                INSERT INTO shifts(day, slot, employee)
                VALUES (?, ?, NULL)
                """,
                ("2027-01-03", slot),
            )

        count = self.c.execute(
            """
            SELECT COUNT(*) FROM shifts
            WHERE day=? AND employee IS NULL
            """,
            ("2027-01-03",),
        ).fetchone()[0]

        self.assertEqual(count, 3)

    def test_database_indexes_exist(self):
        indexes = {
            row["name"]: row["unique"]
            for row in self.c.execute(
                "PRAGMA index_list(shifts)"
            )
        }

        self.assertEqual(
            indexes["uq_shifts_employee_day"], 1
        )
        self.assertEqual(
            indexes["uq_shifts_employee_off"], 1
        )
        self.assertIn(
            "idx_shifts_original_off", indexes
        )

    def test_database_transaction_rollback(self):
        self.c.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            with database.connection() as c:
                for slot in (3, 4):
                    c.execute(
                        """
                        INSERT INTO shifts(day, slot, employee)
                        VALUES (?, ?, ?)
                        """,
                        ("2027-01-03", slot, 4),
                    )

        count = self.c.execute(
            "SELECT COUNT(*) FROM shifts"
        ).fetchone()[0]

        self.assertEqual(count, 0)

    def test_database_init_preserves_records(self):
        self.generate("2027-01")
        self.c.commit()

        before = list(self.c.iterdump())

        database.init()
        database.init()

        after = list(self.c.iterdump())

        self.assertEqual(before, after)

    def test_database_migration_restores_indexes(self):
        self.generate("2027-01")

        self.c.execute(
            "DROP INDEX uq_shifts_employee_day"
        )
        self.c.execute(
            "DROP INDEX uq_shifts_employee_off"
        )
        self.c.commit()

        before = self.c.execute(
            "SELECT * FROM shifts ORDER BY day, slot"
        ).fetchall()

        database.init()

        after = self.c.execute(
            "SELECT * FROM shifts ORDER BY day, slot"
        ).fetchall()

        self.assertEqual(before, after)

        indexes = {
            row["name"]
            for row in self.c.execute(
                "PRAGMA index_list(shifts)"
            )
        }

        self.assertIn("uq_shifts_employee_day", indexes)
        self.assertIn("uq_shifts_employee_off", indexes)

    def test_database_migration_atomic_failure(self):
        self.c.execute(
            "DROP INDEX uq_shifts_employee_day"
        )
        self.c.execute(
            "DROP INDEX uq_shifts_employee_off"
        )

        for slot in (3, 4):
            self.c.execute(
                """
                INSERT INTO shifts(day, slot, employee)
                VALUES (?, ?, ?)
                """,
                ("2027-01-03", slot, 4),
            )

        self.c.commit()
        before = list(self.c.iterdump())

        with self.assertRaises(sqlite3.IntegrityError):
            database.init()

        after = list(self.c.iterdump())
        self.assertEqual(before, after)

    def test_database_migration_partial_failure(self):
        self.c.execute(
            "DROP INDEX uq_shifts_employee_day"
        )
        self.c.execute(
            "DROP INDEX uq_shifts_employee_off"
        )

        for day in ("2027-01-03", "2027-01-10"):
            self.c.execute(
                """
                INSERT INTO shifts(day, slot, employee, off)
                VALUES (?, ?, ?, ?)
                """,
                (day, 3, 4, "2027-01-02"),
            )

        self.c.commit()
        before = list(self.c.iterdump())

        with self.assertRaises(sqlite3.IntegrityError):
            database.init()

        after = list(self.c.iterdump())
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
