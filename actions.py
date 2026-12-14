import datetime as dt


from schedule import (
    SHIFTS,
    date,
    get_holidays,
    is_workday,
    is_closed_day,
    month,
    generate,
    validate_generation_order,
)
from security import hashpw


def save_employee(c, x, u, action):
    name = x["name"].strip()
    day = int(x["day"])

    morning = int(x.get("morning", 1))
    afternoon = int(x.get("afternoon", 1))
    overnight = int(x.get("overnight", 0))

    if not name or not 1 <= day <= 6:
        raise ValueError("Nome ou folga inválida")

    if any(turn not in (0, 1) for turn in (morning, afternoon, overnight)):
        raise ValueError("Turno inválido")

    if (morning, afternoon, overnight) not in (
        (1, 1, 0),
        (0, 0, 1),
    ):
        raise ValueError(
            "Selecione a equipe da manhã e tarde ou da madrugada."
        )

    employee_id = int(x.get("id") or 0)

    duplicate = c.execute(
        """
        SELECT id, active
        FROM employees
        WHERE LOWER(TRIM(name)) = LOWER(TRIM(?))
        AND id <> ?
        """,
        (name, employee_id),
    ).fetchall()

    if any(employee["active"] for employee in duplicate):
        raise ValueError("Já existe um funcionário ativo com esse nome.")

    if not employee_id and duplicate:
        raise ValueError(
            "Funcionário já cadastrado. Reative o cadastro existente."
        )

    if x.get("id"):
        employee = c.execute(
            "SELECT * FROM employees WHERE id=?",
            (employee_id,),
        ).fetchone()

        if not employee:
            raise ValueError("Funcionário não encontrado.")

        allowed_slots = (
            (2,) if overnight else (3, 4, 5)
        )

        team_changed = (
            employee["morning"],
            employee["afternoon"],
            employee["overnight"],
        ) != (morning, afternoon, overnight)

        if team_changed:
            future_shifts = c.execute(
                """
                SELECT day, slot
                FROM shifts
                WHERE employee=?
                AND day >= ?
                """,
                (employee_id, str(dt.date.today())),
            ).fetchall()

            if any(
                shift["slot"] not in allowed_slots
                for shift in future_shifts
            ):
                raise ValueError(
                    "Funcionário possui escalas incompatíveis "
                    "com a nova equipe."
                )

        c.execute(
            """
            UPDATE employees
            SET name=?, day=?, morning=?, afternoon=?, overnight=?
            WHERE id=?
            """,
            (name, day, morning, afternoon, overnight, x["id"]),
        )
    else:
        c.execute(
            """
            INSERT INTO employees(name, day, morning, afternoon, overnight)
            VALUES(?,?,?,?,?)
            """,
            (name, day, morning, afternoon, overnight),
        )


def toggle_employee(c, x, u, action):
    employee = c.execute(
        "SELECT * FROM employees WHERE id=?",
        (x["id"],),
    ).fetchone()

    if not employee:
        raise ValueError("Funcionário não encontrado.")

    if employee["active"]:
        future_shift = c.execute(
            """
            SELECT day
            FROM shifts
            WHERE employee=?
            AND day >= ?
            ORDER BY day
            LIMIT 1
            """,
            (employee["id"], str(dt.date.today())),
        ).fetchone()

        if future_shift:
            raise ValueError(
                "Funcionário possui escalas futuras ou no dia atual. "
                "Reorganize a escala antes de desativá-lo."
            )

    if not employee["active"]:
        duplicate = c.execute(
            """
            SELECT id
            FROM employees
            WHERE LOWER(TRIM(name)) = LOWER(TRIM(?))
            AND active = 1
            AND id <> ?
            """,
            (employee["name"], employee["id"]),
        ).fetchone()

        if duplicate:
            raise ValueError(
                "Já existe um funcionário ativo com esse nome."
            )

        turns = (
            employee["morning"],
            employee["afternoon"],
            employee["overnight"],
        )

        if turns not in ((1, 1, 0), (0, 0, 1)):
            raise ValueError(
                "Corrija a equipe antes de reativar o funcionário."
            )

    c.execute(
        "UPDATE employees SET active=1-active WHERE id=?",
        (x["id"],),
    )


def save_absence(c, x, u, action):
    employee_id = int(x["employee"])
    start = date(x["start"])
    end = date(x["end"])
    kind = x["kind"].strip()

    if start > end:
        raise ValueError("Período inválido.")

    if kind not in ("Folga", "Férias", "Afastamento"):
        raise ValueError("Tipo de registro inválido.")

    employee = c.execute(
        "SELECT * FROM employees WHERE id=?",
        (employee_id,),
    ).fetchone()

    if not employee or not employee["active"]:
        raise ValueError("Funcionário inválido ou inativo.")

    if kind == "Folga":
        if not u or u["role"] != "admin":
            raise ValueError(
                "Somente o administrador pode autorizar folgas."
            )

        if start != end:
            raise ValueError(
                "Cadastre uma folga por domingo."
            )

        if start.weekday() != 6:
            raise ValueError(
                "A folga solicitada deve ser em um domingo."
            )

        if is_closed_day(start):
            raise ValueError(
                "O estabelecimento já estará fechado nesta data."
            )

    conflicting_shift = c.execute(
        """
        SELECT day
        FROM shifts
        WHERE employee=?
        AND day BETWEEN ? AND ?
        ORDER BY day
        LIMIT 1
        """,
        (employee_id, str(start), str(end)),
    ).fetchone()

    if conflicting_shift:
        raise ValueError(
            "O funcionário já está escalado em "
            f"{conflicting_shift['day']}. "
            "Reorganize a escala antes de cadastrar "
            "a indisponibilidade."
        )

    conflicting_off = c.execute(
        """
        SELECT off
        FROM shifts
        WHERE employee=?
        AND off BETWEEN ? AND ?
        ORDER BY off
        LIMIT 1
        """,
        (employee_id, str(start), str(end)),
    ).fetchone()

    if conflicting_off:
        raise ValueError(
            "O funcionário possui folga compensatória em "
            f"{conflicting_off['off']}. "
            "Regularize a folga antes de cadastrar "
            "a indisponibilidade."
        )

    existing = c.execute(
        """
        SELECT 1
        FROM absences
        WHERE employee=?
        AND start <= ?
        AND end >= ?
        """,
        (employee_id, str(end), str(start)),
    ).fetchone()

    if existing:
        raise ValueError(
            "O funcionário já possui uma indisponibilidade "
            "nesse período."
        )

    c.execute(
        """
        INSERT INTO absences (
            employee,
            start,
            end,
            kind
        )
        VALUES (?, ?, ?, ?)
        """,
        (
            employee_id,
            str(start),
            str(end),
            kind,
        ),
    )


def remove_absence(c, x, u, action):
    absence = c.execute(
        "SELECT * FROM absences WHERE id=?",
        (x["id"],),
    ).fetchone()

    if not absence:
        raise ValueError("Registro não encontrado.")

    if absence["kind"] == "Folga":
        if not u or u["role"] != "admin":
            raise ValueError(
                "Somente o administrador pode cancelar folgas."
            )

    c.execute(
        "DELETE FROM absences WHERE id=?",
        (x["id"],),
    )


def save_holiday(c, x, u, action):
    holiday_date = date(x["day"])
    name = x["name"].strip()

    if not name:
        raise ValueError("Informe o nome do feriado.")

    if holiday_date in get_holidays(holiday_date.year):
        raise ValueError(
            "Este feriado nacional já está cadastrado automaticamente."
        )

    locked = c.execute(
        "SELECT locked FROM months WHERE month=?",
        (str(holiday_date)[:7],),
    ).fetchone()

    if locked and locked["locked"]:
        raise ValueError("Mês bloqueado")

    if holiday_date <= dt.date.today():
        raise ValueError(
            "Feriados de hoje ou anteriores não podem ser alterados."
        )

    if not is_workday(c, holiday_date) and not is_closed_day(holiday_date):
        later_shift = c.execute(
            "SELECT 1 FROM shifts WHERE day >= ? LIMIT 1",
            (str(holiday_date),),
        ).fetchone()
        if later_shift:
            raise ValueError(
                "Existem escalas nesta data ou posteriores. "
                "Regularize a escala antes de cadastrar o feriado."
            )

    existing_off = c.execute(
        """
        SELECT 1
        FROM shifts
        WHERE off=?
        AND employee IS NOT NULL
        """,
        (str(holiday_date),),
    ).fetchone()

    if existing_off:
        raise ValueError(
            "Existem folgas concedidas nesta data. "
            "Resolva os conflitos antes de cadastrar o feriado."
        )

    c.execute(
        """
        INSERT OR REPLACE INTO holidays
        VALUES (?, ?)
        """,
        (str(holiday_date), name),
    )


def remove_holiday(c, x, u, action):
    holiday_date = date(x["day"])

    if holiday_date in get_holidays(holiday_date.year):
        raise ValueError(
            "Feriados nacionais não podem ser excluídos."
        )

    locked = c.execute(
        "SELECT locked FROM months WHERE month=?",
        (str(holiday_date)[:7],),
    ).fetchone()

    if locked and locked["locked"]:
        raise ValueError("Mês bloqueado")

    if holiday_date <= dt.date.today():
        raise ValueError(
            "Feriados de hoje ou anteriores não podem ser alterados."
        )

    existing = c.execute(
        """
        SELECT 1
        FROM shifts
        WHERE day=?
        OR (
            original_off=?
            AND off_status IN ('pending', 'authorized')
        )
        """,
        (str(holiday_date), str(holiday_date)),
    ).fetchone()

    if existing:
        raise ValueError(
            "Este feriado está vinculado a uma escala "
            "ou autorização de folga."
        )

    c.execute(
        "DELETE FROM holidays WHERE day=?",
        (str(holiday_date),),
    )


def generate_schedule(c, x, u, action):
    c.execute("SAVEPOINT schedule_action")

    try:
        _generate_schedule(c, x, u, action)
    except Exception:
        c.execute("ROLLBACK TO SAVEPOINT schedule_action")
        c.execute("RELEASE SAVEPOINT schedule_action")
        raise
    else:
        c.execute("RELEASE SAVEPOINT schedule_action")


def _generate_schedule(c, x, u, action):
    m = x["month"]
    start, end = month(m)

    if action == "regenerate":
        locked = c.execute(
            "SELECT locked FROM months WHERE month = ?",
            (m,),
        ).fetchone()

        if locked and locked["locked"]:
            raise ValueError("Mês bloqueado")

        authorized = c.execute(
            """
            SELECT 1
            FROM shifts
            WHERE day BETWEEN ? AND ?
            AND off_status = 'authorized'
            """,
            (str(start), str(end)),
        ).fetchone()

        if authorized:
            raise ValueError(
                "Este mês possui folgas autorizadas. "
                "Não é possível regerar a escala."
            )
        future_schedule = c.execute(
            """
            SELECT MIN(day) AS day
            FROM shifts
            WHERE day > ?
            """,
            (str(end),),
        ).fetchone()

        if future_schedule["day"]:
            future_month = future_schedule["day"][:7]

            raise ValueError(
                "Não é possível regerar este mês, "
                f"pois existem escalas posteriores ({future_month}). "
                "O revezamento precisa ser preservado."
            )

        c.execute(
            """
            DELETE FROM shifts
            WHERE day BETWEEN ? AND ?
            AND day > ?
            """,
            (str(start), str(end), str(dt.date.today())),
        )

    generate(c, m)


def update_schedule(c, x, u, action):
    m = x["month"]
    month(m)
    c.execute("INSERT OR IGNORE INTO months(month) VALUES(?)", (m,))
    locked = c.execute(
        "SELECT locked FROM months WHERE month=?", (m,)
    ).fetchone()[0]
    if action == "lock":
        c.execute(
            "UPDATE months SET locked=1-locked WHERE month=?", (m,)
        )
    elif locked:
        raise ValueError("Mês bloqueado")
    elif action == "notes":
        c.execute(
            "UPDATE months SET notes=? WHERE month=?", (x["notes"], m)
        )
    else:
        d = date(x["day"])

        if d <= dt.date.today():
            raise ValueError(
                "Escalas de hoje ou de dias anteriores "
                "não podem ser alteradas."
            )

        off = date(x["off"]) if x.get("off") else None
        slot = int(x["slot"])
        eid = int(x["employee"]) if x["employee"] else None

        existing = c.execute(
            """
            SELECT *
            FROM shifts
            WHERE day = ? AND slot = ?
            """,
            (str(d), slot),
        ).fetchone()

        if not existing:
            validate_generation_order(c, m)

        if existing and existing["off_status"] == "authorized":
            raise ValueError(
                "Esta escala possui uma folga autorizada "
                "e não pode ser alterada pela edição comum."
            )

        original_off = None
        off_status = None

        shift = next(
            (s for s in SHIFTS if s["slot"] == slot),
            None,
        )

        if not is_workday(c, d) or str(d)[:7] != m:
            raise ValueError("Data inválida")

        if is_closed_day(d):
            raise ValueError(
                "O estabelecimento estará fechado nesta data."
            )

        if slot in (0, 1):
            raise ValueError(
                "Escalas antigas não podem ser editadas. "
                "Regenere a escala para utilizar os turnos atuais."
            )

        elif shift is None:
            raise ValueError("Turno inválido")

        elif d.weekday() == 6:
            original_off = d + dt.timedelta(
                days=shift["off_days"]
            )

            if is_workday(c, original_off):
                if off is not None:
                    raise ValueError(
                        "A alteração da folga exige "
                        "autorização do administrador."
                    )

                off_status = "pending"

            else:
                if eid and off != original_off:
                    raise ValueError(
                        "Folga incompatível com o turno."
                    )

                off_status = "normal"

        else:
            if off is not None:
                raise ValueError(
                    "Feriado remunerado não possui folga."
                )

            off_status = "not_required"
        e = (
            c.execute(
                "SELECT * FROM employees WHERE id=?", (eid,)
            ).fetchone()
            if eid
            else None
        )
        if eid and not e:
            raise ValueError("Funcionário inválido")

        if e and not e["active"]:
            raise ValueError("Funcionário inativo")

        if e and shift and not e[shift["turn"]]:
            raise ValueError(
                "Funcionário indisponível para este turno"
            )
        if (
            eid
            and c.execute(
                "SELECT 1 FROM shifts WHERE day=? AND slot<>? AND employee=?",
                (str(d), slot, eid),
            ).fetchone()
        ):
            raise ValueError("Funcionário duplicado")
        if eid and off is not None and c.execute(
            """
            SELECT 1 FROM shifts
            WHERE employee = ?
            AND off = ?
            AND NOT (day = ? AND slot = ?)
            """,
            (eid, str(off), str(d), slot),
        ).fetchone():
            raise ValueError("Funcionário já possui folga nessa data.")
        if eid:
            absence = c.execute(
                """
                SELECT kind
                FROM absences
                WHERE employee=?
                AND ? BETWEEN start AND end
                """,
                (eid, str(d)),
            ).fetchone()

            if absence:
                messages = {
                    "Folga": "Funcionário possui folga autorizada nesta data.",
                    "Férias": "Funcionário está de férias nesta data.",
                    "Afastamento": "Funcionário está afastado nesta data.",
                }

                raise ValueError(
                    messages.get(
                        absence["kind"],
                        "Funcionário indisponível nesta data.",
                    )
                )
        if eid and off is not None:
            off_absence = c.execute(
                """
                SELECT 1
                FROM absences
                WHERE employee=?
                AND ? BETWEEN start AND end
                """,
                (eid, str(off)),
            ).fetchone()

            if off_absence:
                raise ValueError(
                    "A folga compensatória coincide com uma "
                    "indisponibilidade do funcionário."
                )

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
            """,
            (
                str(d),
                slot,
                eid,
                e["name"] if e else "",
                str(off) if off and eid else None,
                x["hours"],
                off_status,
                str(original_off) if original_off else None,
            ),
        )


def authorize_off(c, x, u, action):
    if not u or u["role"] != "admin":
        raise ValueError(
            "Somente o administrador pode autorizar folgas."
        )

    m = x["month"]
    d = date(x["day"])
    slot = int(x["slot"])
    new_off = date(x["off"])
    reason = (x.get("reason") or "").strip()

    if new_off <= dt.date.today():
        raise ValueError(
            "A nova folga deve ser em uma data futura."
        )

    if str(d)[:7] != m:
        raise ValueError("Data incompatível com o mês.")

    locked = c.execute(
        "SELECT locked FROM months WHERE month=?",
        (m,),
    ).fetchone()

    if locked and locked["locked"]:
        raise ValueError("Mês bloqueado")

    shift = c.execute(
        """
        SELECT *
        FROM shifts
        WHERE day=? AND slot=?
        """,
        (str(d), slot),
    ).fetchone()

    if not shift or not shift["employee"]:
        raise ValueError("Escala não encontrada.")

    if shift["off_status"] != "pending":
        raise ValueError(
            "Esta escala não possui autorização pendente."
        )

    if not shift["original_off"]:
        raise ValueError(
            "A escala não possui uma folga original."
        )

    original_off = date(shift["original_off"])

    if not is_workday(c, original_off):
        raise ValueError(
            "A folga original não possui mais conflito "
            "com domingos ou feriados."
        )

    if is_workday(c, new_off):
        raise ValueError(
            "A nova folga não pode coincidir "
            "com domingos ou feriados."
        )

    existing_off = c.execute(
        """
        SELECT 1
        FROM shifts
        WHERE employee=?
        AND off=?
        AND NOT (day=? AND slot=?)
        """,
        (
            shift["employee"],
            str(new_off),
            str(d),
            slot,
        ),
    ).fetchone()

    if existing_off:
        raise ValueError(
            "O funcionário já possui folga nessa data."
        )

    absence = c.execute(
        """
        SELECT 1
        FROM absences
        WHERE employee=?
        AND ? BETWEEN start AND end
        """,
        (shift["employee"], str(new_off)),
    ).fetchone()

    if absence:
        raise ValueError(
            "O funcionário está afastado nessa data."
        )

    result = c.execute(
        """
        UPDATE shifts
        SET off=?,
            off_status='authorized',
            authorized_by=?,
            authorized_at=?,
            authorization_reason=?
        WHERE day=? AND slot=?
        AND off_status='pending'
        """,
        (
            str(new_off),
            u["id"],
            dt.datetime.now(dt.timezone.utc).isoformat(),
            reason,
            str(d),
            slot,
        ),
    )
    if result.rowcount != 1:
        raise ValueError(
            "Esta folga não está mais aguardando autorização."
        )


def save_user(c, x, u, action):
    if u["role"] != "admin":
        raise ValueError("Somente administrador")
    if len(x["password"]) < 12 or x["role"] not in (
        "admin",
        "editor",
        "viewer",
    ):
        raise ValueError(
            "Senha mínima de 12 caracteres ou perfil inválido"
        )
    c.execute(
        "INSERT INTO users(name,password,role) VALUES(?,?,?)",
        (x["name"], hashpw(x["password"]), x["role"]),
    )
