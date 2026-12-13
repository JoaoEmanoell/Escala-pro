import io
import datetime as dt

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment


def format_date(value):
    if not value:
        return ""

    return dt.date.fromisoformat(value).strftime("%d/%m/%Y")


def get_off_status(shift):
    if not shift["employee"]:
        return "Sem funcionário"

    status = shift.get("off_status")

    if status == "pending":
        return "Aguardando autorização"

    if status == "authorized":
        return "Folga autorizada"

    if shift["off"]:
        return "Folga normal"

    if status == "not_required":
        return "Feriado remunerado"

    if dt.date.fromisoformat(shift["day"]).weekday() == 6:
        return "Folga não definida"

    return "Feriado remunerado"


def export_excel(data):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Escala"

    headers = [
        "Data",
        "Funcionário",
        "Turno",
        "Horário",
        "Folga original",
        "Folga concedida",
        "Situação",
        "Autorizado por (ID)",
        "Data da autorização (UTC)",
        "Justificativa",
    ]

    sheet.append(headers)

    for cell in sheet[1]:
        cell.font = Font(
            bold=True,
            color="FFFFFF",
        )

        cell.fill = PatternFill(
            fill_type="solid",
            fgColor="176B78",
        )

        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
        )

    sheet.row_dimensions[1].height = 30

    holiday_names = {
        h["day"]: h["name"]
        for h in data["holidays"]
    }

    status_colors = {
        "Folga normal": "E2F0D9",
        "Folga autorizada": "C6EFCE",
        "Aguardando autorização": "FFF2CC",
        "Feriado remunerado": "E7E6E6",
        "Sem funcionário": "FFC7CE",
        "Folga não definida": "FFF2CC",
    }

    closed_days = {
        item["day"]: item["name"]
        for item in data.get("closed_days", [])
    }

    records = [
        shift
        for shift in data["shifts"]
        if shift["day"] not in closed_days
    ]

    for day, name in closed_days.items():
        records.append({
            "day": day,
            "closed": True,
            "closed_name": name,
        })

    records.sort(
        key=lambda item: (
            item["day"],
            item.get("slot", -1),
        )
    )

    for shift in records:
        if shift.get("closed"):
            sheet.append([
                f"{format_date(shift['day'])} - {shift['closed_name']}",
                "",
                "",
                "",
                "",
                "",
                "Estabelecimento fechado",
                "",
                "",
                "",
            ])

            for cell in sheet[sheet.max_row]:
                cell.fill = PatternFill(
                    fill_type="solid",
                    fgColor="F1F5F9",
                )

                cell.font = Font(
                    bold=True,
                    color="475569",
                )

                cell.alignment = Alignment(
                    vertical="center",
                    wrap_text=True,
                )

            sheet.row_dimensions[sheet.max_row].height = 32

            continue
        day = format_date(shift["day"])

        if shift["day"] in holiday_names:
            day = (
                f"{day} - "
                f"{holiday_names[shift['day']]}"
            )

        status = get_off_status(shift)

        authorized_at = shift.get("authorized_at")

        if authorized_at:
            authorized_at = dt.datetime.fromisoformat(
                authorized_at
            ).strftime("%d/%m/%Y %H:%M")

        sheet.append([
            day,
            shift["name"],
            shift["turn"],
            shift["hours"],
            format_date(shift.get("original_off")),
            format_date(shift["off"]),
            status,
            shift.get("authorized_by"),
            authorized_at or "",
            shift.get("authorization_reason") or "",
        ])

        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"

            cell.alignment = Alignment(
                vertical="center",
                wrap_text=True,
            )

        status_cell = sheet.cell(
            row=sheet.max_row,
            column=7,
        )

        status_cell.fill = PatternFill(
            fill_type="solid",
            fgColor=status_colors[status],
        )

        status_cell.font = Font(bold=True)

        sheet.row_dimensions[sheet.max_row].height = 32

    last_data_row = sheet.max_row

    sheet.auto_filter.ref = f"A1:J{last_data_row}"

    sheet.append([])

    sheet.append([
        "Observações",
        data["meta"]["notes"],
    ])

    sheet.cell(sheet.max_row, 1).font = Font(bold=True)
    sheet.cell(sheet.max_row, 2).data_type = "s"

    sheet.freeze_panes = "A2"

    column_widths = {
        "A": 45,
        "B": 30,
        "C": 30,
        "D": 40,
        "E": 20,
        "F": 20,
        "G": 30,
        "H": 22,
        "I": 28,
        "J": 50,
    }

    for column, width in column_widths.items():
        sheet.column_dimensions[column].width = width

    file = io.BytesIO()
    workbook.save(file)

    return file.getvalue()
