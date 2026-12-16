import io
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from utils.google_oauth import get_access_token

_SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"


def _sheets_post(path: str, body: dict, token: str) -> dict:
    req = Request(
        f"{_SHEETS_API}{path}",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read())
    except HTTPError as e:
        raise RuntimeError(f"Sheets API {e.code}: {e.read().decode(errors='ignore')}") from e


def build_xlsx(sheets: dict[str, list[list]]) -> io.BytesIO:
    wb = Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = str(name)[:31] or "Sheet"
        for row in rows:
            ws.append(list(row))
        if rows and rows[0]:
            ws.freeze_panes = "A2"
            last_col = get_column_letter(len(rows[0]))
            ws.auto_filter.ref = f"A1:{last_col}{max(len(rows), 1)}"
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return bio


def build_google_sheet(user_id: str, title: str, sheets: dict[str, list[list]]) -> str:
    token = get_access_token(user_id)
    items = list(sheets.items())
    created = _sheets_post(
        "",
        {
            "properties": {"title": title},
            "sheets": [
                {"properties": {"sheetId": idx, "title": str(name)[:100], "gridProperties": {"frozenRowCount": 1}}}
                for idx, (name, _) in enumerate(items)
            ],
        },
        token,
    )
    sid = created["spreadsheetId"]

    _sheets_post(
        f"/{sid}/values:batchUpdate",
        {
            "valueInputOption": "USER_ENTERED",
            "data": [
                {"range": f"'{name}'!A1", "values": rows}
                for name, rows in items
                if rows
            ],
        },
        token,
    )

    filter_reqs = [
        {
            "setBasicFilter": {
                "filter": {
                    "range": {
                        "sheetId": idx,
                        "startRowIndex": 0,
                        "endRowIndex": max(len(rows), 2),
                        "startColumnIndex": 0,
                        "endColumnIndex": len(rows[0]),
                    }
                }
            }
        }
        for idx, (_, rows) in enumerate(items)
        if rows and rows[0]
    ]
    if filter_reqs:
        _sheets_post(f"/{sid}:batchUpdate", {"requests": filter_reqs}, token)

    return created["spreadsheetUrl"]
