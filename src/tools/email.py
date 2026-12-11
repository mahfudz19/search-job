import base64
import json
import os
import time
from email.message import EmailMessage
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from tools import tool

_TOKEN_CACHE = {"token": None, "expires_at": 0.0}
_BASE_URL = "https://gmail.googleapis.com/gmail/v1/users/me"
_MAX_BODY_CHARS = 3000


def _access_token() -> str:
    if _TOKEN_CACHE["token"] and time.time() < _TOKEN_CACHE["expires_at"]:
        return _TOKEN_CACHE["token"]

    data = urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "refresh_token": os.environ["GOOGLE_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    }).encode()

    req = Request("https://oauth2.googleapis.com/token", data=data, method="POST")
    with urlopen(req, timeout=10) as resp:
        res = json.loads(resp.read())

    _TOKEN_CACHE["token"] = res["access_token"]
    _TOKEN_CACHE["expires_at"] = time.time() + res.get("expires_in", 3600) - 60
    return _TOKEN_CACHE["token"]


def _api(method: str, path: str, params: list[tuple[str, str]] | dict | None = None, body: dict | None = None) -> dict | None:
    url = f"{_BASE_URL}{path}"
    if params:
        url = f"{url}?{urlencode(params, doseq=True)}"

    headers = {"Authorization": f"Bearer {_access_token()}"}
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
        raise RuntimeError(f"Gmail API {e.code}: {e.read().decode(errors='ignore')}")


def _headers_map(payload: dict) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}


def _extract_text(payload: dict) -> str:
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        raw = base64.urlsafe_b64decode(payload["body"]["data"] + "==")
        return raw.decode("utf-8", errors="replace")
    for part in payload.get("parts", []):
        text = _extract_text(part)
        if text:
            return text
    if payload.get("body", {}).get("data"):
        raw = base64.urlsafe_b64decode(payload["body"]["data"] + "==")
        return raw.decode("utf-8", errors="replace")
    return ""


def _build_raw(to: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def _require(args: dict, *keys: str) -> str | None:
    missing = [k for k in keys if not str(args.get(k) or "").strip()]
    return f"Field wajib kosong: {', '.join(missing)}" if missing else None


@tool(
    "gmail",
    "Kelola Gmail: list, read, draft (buat/edit), send, atau delete (ke Trash). "
    "WAJIB konfirmasi penerima, subjek, dan isi ke user (atau buat draft dulu) sebelum memanggil send atau delete.",
    {
        "action": {"type": "string", "enum": ["list", "read", "draft", "send", "delete"]},
        "query": {"type": "string", "description": "Query Gmail, misal 'after:2026/12/01 before:2026/12/12', 'is:unread', 'from:hr@x.com' (untuk list)"},
        "limit": {"type": "integer", "description": "Jumlah maksimal email, default 10, maks 20 (untuk list)"},
        "message_id": {"type": "string", "description": "ID email (untuk read, delete)"},
        "draft_id": {"type": "string", "description": "ID draft (opsional untuk edit draft atau kirim draft)"},
        "to": {"type": "string", "description": "Email penerima (untuk draft/send)"},
        "subject": {"type": "string", "description": "Subjek email (untuk draft/send)"},
        "body": {"type": "string", "description": "Isi teks email (untuk draft/send)"},
    },
    ["action"],
)
def _gmail(args, pending_actions):
    action = args["action"]

    if action == "list":
        params: dict[str, str | int] = {"maxResults": min(args.get("limit", 10), 20)}
        if args.get("query"):
            params["q"] = args["query"]
        refs = (_api("GET", "/messages", params=params) or {}).get("messages", [])
        emails = []
        for ref in refs:
            msg = _api(
                "GET",
                f"/messages/{quote(ref['id'], safe='')}",
                params=[
                    ("format", "metadata"),
                    ("metadataHeaders", "From"),
                    ("metadataHeaders", "Subject"),
                    ("metadataHeaders", "Date"),
                ],
            ) or {}
            hdrs = _headers_map(msg.get("payload", {}))
            emails.append({
                "id": msg.get("id"),
                "threadId": msg.get("threadId"),
                "from": hdrs.get("from", ""),
                "subject": hdrs.get("subject", "(tanpa subjek)"),
                "date": hdrs.get("date", ""),
                "snippet": msg.get("snippet", ""),
            })
        return {
            "emails": emails,
            "note": "Selesai. Jangan panggil gmail lagi dengan parameter sama, langsung balas ke user.",
        }

    if action == "read":
        if err := _require(args, "message_id"):
            return {"error": err}
        msg = _api("GET", f"/messages/{quote(args['message_id'], safe='')}", params={"format": "full"}) or {}
        payload = msg.get("payload", {})
        hdrs = _headers_map(payload)
        body = (_extract_text(payload) or msg.get("snippet", "")).strip()[:_MAX_BODY_CHARS]
        return {
            "id": msg.get("id"),
            "threadId": msg.get("threadId"),
            "from": hdrs.get("from", ""),
            "to": hdrs.get("to", ""),
            "subject": hdrs.get("subject", "(tanpa subjek)"),
            "date": hdrs.get("date", ""),
            "body": body,
        }

    if action == "draft":
        if err := _require(args, "to", "subject", "body"):
            return {"error": err}
        raw = _build_raw(args["to"], args["subject"], args["body"])
        payload = {"message": {"raw": raw}}
        if args.get("draft_id"):
            res = _api("PUT", f"/drafts/{quote(args['draft_id'], safe='')}", body=payload) or {}
        else:
            res = _api("POST", "/drafts", body=payload) or {}
        return {"ok": True, "draft_id": res.get("id"), "message_id": (res.get("message") or {}).get("id")}

    if action == "send":
        if args.get("draft_id"):
            res = _api("POST", "/drafts/send", body={"id": args["draft_id"]}) or {}
        else:
            if err := _require(args, "to", "subject", "body"):
                return {"error": err}
            raw = _build_raw(args["to"], args["subject"], args["body"])
            res = _api("POST", "/messages/send", body={"raw": raw}) or {}
        return {"ok": True, "id": res.get("id"), "threadId": res.get("threadId")}

    if action == "delete":
        if err := _require(args, "message_id"):
            return {"error": err}
        _api("POST", f"/messages/{quote(args['message_id'], safe='')}/trash")
        return {"ok": True, "trashed": args["message_id"]}

    return {"error": f"Action {action} tidak dikenal"}
