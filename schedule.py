import calendar
import datetime as dt
import holidays
from dateutil.easter import easter


def date(s):
    return dt.date.fromisoformat(s)


def get_holidays(year):
    return holidays.Brazil(
        years=year,
        language="pt_BR",
        categories="public"
    )


def get_closed_days(year):
    return {
        dt.date(year, 1, 1): "Ano-Novo",
        easter(year): "Páscoa",
        dt.date(year, 12, 25): "Natal",
        dt.date(year, 12, 31): "Réveillon",
    }


def is_closed_day(d):
    return d in get_closed_days(d.year)


def is_workday(c, d):
    if d.weekday() == 6:
        return True

    if d in get_holidays(d.year):
        return True

    holiday = c.execute(
        "SELECT 1 FROM holidays WHERE day = ?",
        (str(d),),
    ).fetchone()

    return holiday is not None


def has_off_conflict(c, off):
    if off is None:
        return False

    return is_workday(c, off)


def is_valid_off(c, employee_id, off):
    if has_off_conflict(c, off):
        return False

    existing_off = c.execute(
        """
        SELECT 1
        FROM shifts
        WHERE employee = ?
        AND off = ?
        """,
        (employee_id, str(off)),
    ).fetchone()

    if existing_off is not None:
        return False

    absence = c.execute(
        """
        SELECT 1
        FROM absences
        WHERE employee = ?
        AND ? BETWEEN start AND end
        """,
        (employee_id, str(off)),
    ).fetchone()

    return absence is None


def month(s):
    d = date(s + "-01")
    return d, d.replace(day=calendar.monthrange(d.year, d.month)[1])


def rows(c, q, args=()):
    return [dict(r) for r in c.execute(q, args)]


SHIFTS = [
    {
        "slot": 2,
        "turn": "overnight",
        "name": "Madrugada",
        "hours": "00:00–03:00 / 03:15–06:00",
        "off_days": 1,
    },
    {
        "slot": 3,
        "turn": "morning",
        "name": "Manhã - Piscina externa",
        "hours": "07:00–10:00 / 10:15–13:15",
        "off_days": -1,
    },
    {
        "slot": 4,
        "turn": "morning",
        "name": "Manhã - Limpeza",
        "hours": "07:00–10:15 / 10:30–13:15",
        "off_days": -1,
    },
    {
        "slot": 5,
        "turn": "afternoon",
        "name": "Tarde",
        "hours": "12:00–16:00 / 16:30–19:30",
        "off_days": 1,
    },
]


def validate_generation_order(c, m):
    start, end = month(m)

    history = c.execute(
        """
        SELECT MIN(day) AS first_day,
               MAX(day) AS last_day
        FROM shifts
        """
    ).fetchone()

    if not history["last_day"]:
        return

    first_month = history["first_day"][:7]
    last_month = history["last_day"][:7]

    if m < first_month:
        raise ValueError(
            "Não é possível gerar uma escala anterior "
            "ao início do histórico."
        )

    if m < last_month:
        raise ValueError(
            "Existem escalas posteriores a este mês. "
            "O revezamento precisa ser preservado."
        )

    last_date = date(last_month + "-01")

    next_month = (
        last_date.replace(day=28)
        + dt.timedelta(days=4)
    ).replace(day=1)

    expected_month = str(next_month)[:7]

    if m > expected_month:
        raise ValueError(
            f"Gere primeiro a escala de {expected_month} "
            "para manter a continuidade do revezamento."
        )


def generate(c, m):
    c.execute("SAVEPOINT schedule_generation")

    try:
        _generate(c, m)
    except Exception:
        c.execute("ROLLBACK TO SAVEPOINT schedule_generation")
        c.execute("RELEASE SAVEPOINT schedule_generation")
        raise
    else:
        c.execute("RELEASE SAVEPOINT schedule_generation")


def _generate(c, m):
    a, b = month(m)

    validate_generation_order(c, m)

    c.execute(
        "INSERT OR IGNORE INTO months(month) VALUES(?)",
        (m,),
    )

    if c.execute(
        "SELECT locked FROM months WHERE month=?",
        (m,),
    ).fetchone()[0]:
        raise ValueError("Mês bloqueado")

    d = a

    today = dt.date.today()

    while d <= b:
        if d <= today:
            d += dt.timedelta(days=1)
            continue

        existing = rows(
            c,
            "SELECT slot, employee FROM shifts WHERE day=?",
            (str(d),),
        )

        valid_slots = {shift["slot"] for shift in SHIFTS}
        existing_slots = {row["slot"] for row in existing}

        filled_slots = {
            row["slot"]
            for row in existing
            if row["employee"] is not None
        }

        has_legacy = bool(existing_slots - valid_slots)

        if (
            is_workday(c, d)
            and not is_closed_day(d)
            and not has_legacy
        ):
            used_employees = {
                row["employee"]
                for row in existing
                if row["employee"] is not None
            }

            for shift in SHIFTS:
                if shift["slot"] in filled_slots:
                    continue
                candidates = rows(
                    c,
                    """
                    SELECT e.*,
                        (
                            SELECT COUNT(*)
                            FROM shifts s
                            WHERE s.employee = e.id
                            AND s.day < ?
                        ) AS total,
                        (
                            SELECT COUNT(*)
                            FROM shifts s
                            WHERE s.employee = e.id
                            AND s.slot = ?
                            AND s.day < ?
                        ) AS turn_total,
                        (
                            SELECT MAX(s.day)
                            FROM shifts s
                            WHERE s.employee = e.id
                            AND s.day < ?
                        ) AS last
                    FROM employees e
                    WHERE e.active = 1
                    AND NOT EXISTS (
                        SELECT 1
                        FROM absences a
                        WHERE a.employee = e.id
                        AND ? BETWEEN a.start AND a.end
                    )
                    ORDER BY last ASC, total ASC, turn_total ASC, e.id ASC
                    """,
                    (
                        str(d),
                        shift["slot"],
                        str(d),
                        str(d),
                        str(d),
                    ),
                )

                off = None
                original_off = None
                off_status = "not_required"

                if d.weekday() == 6:
                    original_off = d + dt.timedelta(
                        days=shift["off_days"]
                    )

                    if has_off_conflict(c, original_off):
                        off_status = "pending"
                    else:
                        off = original_off
                        off_status = "normal"

                employee = next(
                    (
                        e for e in candidates
                        if e[shift["turn"]]
                        and e["id"] not in used_employees
                        and (
                            off is None
                            or is_valid_off(c, e["id"], off)
                        )
                    ),
                    None,
                )

                if employee is None:
                    raise ValueError(
                        f"Funcionários insuficientes em {d} "
                        f"para o turno {shift['name']}."
                    )

                used_employees.add(employee["id"])

                c.execute(
                    """
                    INSERT INTO shifts (
                        day,
                        slot,
                        employee,
                        name,
                        off,
                        hours,
                        off_status,
                        original_off
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(day, slot) DO UPDATE SET
                        employee = excluded.employee,
                        name = excluded.name,
                        off = excluded.off,
                        hours = excluded.hours,
                        off_status = excluded.off_status,
                        original_off = excluded.original_off
                    WHERE shifts.employee IS NULL
                    AND shifts.off_status IS NOT 'authorized'
                    """,
                    (
                        str(d),
                        shift["slot"],
                        employee["id"] if employee else None,
                        employee["name"] if employee else "",
                        str(off) if off and employee else None,
                        shift["hours"],
                        off_status,
                        str(original_off) if original_off else None,
                    ),
                )

        d += dt.timedelta(days=1)


def get_shift_name(slot):
    for shift in SHIFTS:
        if shift["slot"] == slot:
            return shift["name"]

    return "Escala anterior"


def snapshot(c, m):
    a, b = month(m)
    national_holidays = get_holidays(a.year)
    closed_days = get_closed_days(a.year)

    holiday_list = {str(day): name for day, name in national_holidays.items()}

    manual_holidays = rows(c, "SELECT * FROM holidays ORDER BY day")

    for holiday in manual_holidays:
        holiday_list[holiday["day"]] = holiday["name"]

    return dict(
        closed_days=[
            {
                "day": str(day),
                "name": name,
            }
            for day, name in sorted(closed_days.items())
            if a <= day <= b
        ],
        employees=rows(c, "SELECT * FROM employees ORDER BY name"),
        absences=rows(
            c,
            """
            SELECT a.*, e.name
            FROM absences a
            JOIN employees e ON e.id = a.employee
            ORDER BY start
            """,
        ),
        holidays=[
            {
                "day": day,
                "name": name,
                "automatic": date(day) in national_holidays,
            }
            for day, name in sorted(holiday_list.items())
        ],
        shifts=[
            {
                **shift,
                "turn": get_shift_name(shift["slot"]),
            }
            for shift in rows(
                c,
                """
                SELECT * FROM shifts
                WHERE day BETWEEN ? AND ?
                ORDER BY day, slot
                """,
                (str(a), str(b)),
            )
        ],
        meta=(
            rows(c, "SELECT * FROM months WHERE month=?", (m,))
            or [dict(notes="", locked=0)]
        )[0],
    )
