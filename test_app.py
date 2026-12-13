import datetime as dt
import tempfile
import unittest
import json
import threading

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
    def setUp(self):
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


if __name__ == "__main__":
    unittest.main()
