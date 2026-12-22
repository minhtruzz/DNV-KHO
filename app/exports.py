from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from flask import send_file
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


EXCEL_MIME_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def excel_response(sheet_name, filename, headers, rows):
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = sheet_name[:31]
    worksheet.freeze_panes = "A2"
    worksheet.append(headers)

    for cell in worksheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="203451")
        cell.alignment = Alignment(vertical="center")

    widths = [min(max(len(str(header)) + 2, 12), 40) for header in headers]
    for row in rows:
        worksheet.append([
            float(value) if isinstance(value, Decimal) else value
            for value in row
        ])
        for index, value in enumerate(row, start=1):
            cell = worksheet.cell(worksheet.max_row, index)
            if isinstance(value, str):
                cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell.data_type = "s"
            elif isinstance(value, Decimal):
                cell.number_format = "#,##0.###"
            elif isinstance(value, (datetime, date)):
                cell.number_format = "dd/mm/yyyy hh:mm" if isinstance(value, datetime) else "dd/mm/yyyy"
            widths[index - 1] = min(max(widths[index - 1], len(str(value or "")) + 2), 40)

    worksheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{worksheet.max_row}"
    worksheet.row_dimensions[1].height = 24
    for index, width in enumerate(widths, start=1):
        worksheet.column_dimensions[get_column_letter(index)].width = width

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return send_file(
        output,
        mimetype=EXCEL_MIME_TYPE,
        as_attachment=True,
        download_name=filename,
    )
