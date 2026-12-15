import json
import os
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from tools import get_tool_context, tool
from utils.google_oauth import get_access_token

_CALENDAR_ID = os.environ.get("GOOGLE_CALENDAR_ID", "primary")
_BASE_URL = f"https://www.googleapis.com/calendar/v3/calendars/{quote(_CALENDAR_ID, safe='')}/events"


def _api(method: str, path: str = "", params: dict | None = None, body: dict | None = None) -> dict | None:
    url = f"{_BASE_URL}{path}"
    if params:
        url = f"{url}?{urlencode(params)}"

    uid = get_tool_context().get("user_id")
    headers = {"Authorization": f"Bearer {get_access_token(uid)}"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()

    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else None
    except HTTPError as e:
        raise RuntimeError(f"Calendar API {e.code}: {e.read().decode(errors='ignore')}")


@tool(
    "calendar",
    "Kelola Google Calendar: list, create, atau delete event.",
    {
        "action": {"type": "string", "enum": ["list", "create", "delete"]},
        "time_min": {"type": "string", "description": "ISO8601 WIB, contoh 2026-12-11T00:00:00+07:00 (untuk list)"},
        "time_max": {"type": "string", "description": "ISO8601 WIB (untuk list)"},
        "summary": {"type": "string", "description": "Judul event (untuk create)"},
        "start": {"type": "string", "description": "Waktu mulai ISO8601 +07:00 (untuk create)"},
        "end": {"type": "string", "description": "Waktu selesai ISO8601 +07:00 (untuk create)"},
        "description": {"type": "string", "description": "Catatan opsional (untuk create)"},
        "event_id": {"type": "string", "description": "ID event (untuk delete)"},
    },
    ["action"],
)
def _calendar(args, pending_actions):
    action = args["action"]
    scopes = get_tool_context().get("scopes")
    if scopes is not None and action in ("create", "delete"):
        if "https://www.googleapis.com/auth/calendar.events" not in scopes:
            return {"error": "Izin Calendar hanya baca saja. Kirim /login dan pilih Akses Penuh untuk mengubah agenda."}

    if action == "list":
        params = {
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": 10,
        }
        if args.get("time_min"):
            params["timeMin"] = args["time_min"]
        if args.get("time_max"):
            params["timeMax"] = args["time_max"]
        items = (_api("GET", params=params) or {}).get("items", [])
        events = [
            {
                "id": e["id"],
                "summary": e.get("summary", "(tanpa judul)"),
                "start": e["start"].get("dateTime") or e["start"].get("date"),
                "end": e["end"].get("dateTime") or e["end"].get("date"),
            }
            for e in items
        ]
        return {
            "events": events,
            "note": "Selesai. Jangan panggil calendar lagi dengan parameter sama, langsung balas ke user.",
        }

    if action == "create":
        event = {
            "summary": args["summary"],
            "start": {"dateTime": args["start"], "timeZone": "Asia/Jakarta"},
            "end": {"dateTime": args["end"], "timeZone": "Asia/Jakarta"},
        }
        if args.get("description"):
            event["description"] = args["description"]
        res = _api("POST", body=event) or {}
        return {"ok": True, "id": res.get("id"), "link": res.get("htmlLink")}

    if action == "delete":
        _api("DELETE", path=f"/{quote(args['event_id'], safe='')}")
        return {"ok": True, "deleted": args["event_id"]}

    return {"error": f"Action {action} tidak dikenal"}