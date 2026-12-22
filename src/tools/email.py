
import html
import re
import base64
import json
from email.message import EmailMessage
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from tools import get_tool_context, tool
from utils.google_oauth import get_access_token

_BASE_URL = "https://gmail.googleapis.com/gmail/v1/users/me"
_MAX_BODY_CHARS = 3000


def _api(
    method: str,
    path: str,
    params: list[tuple[str, str]] | dict | None = None,
    body: dict | None = None,
    user_id: str | None = None,
) -> dict | None:
    url = f"{_BASE_URL}{path}"
    if params:
        url = f"{url}?{urlencode(params, doseq=True)}"

    uid = user_id if user_id is not None else get_tool_context().get("user_id")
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
        raise RuntimeError(f"Gmail API {e.code}: {e.read().decode(errors='ignore')}")


def _headers_map(payload: dict) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}


def _clean_html(raw_html: str) -> str:
    text = re.sub(r"(?is)<(style|script)\b[^>]*>.*?</\1>", " ", raw_html)
    text = re.sub(r"(?i)<(br|p|div|tr|li|h[1-6])\b[^>]*>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _decode_b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")


def _extract_text(payload: dict) -> str:
    mime = payload.get("mimeType", "")
    data = payload.get("body", {}).get("data")
    if mime == "text/plain" and data:
        return _decode_b64(data)
    if mime == "text/html" and data:
        return _clean_html(_decode_b64(data))
    for target in ("text/plain", "text/html"):
        for part in payload.get("parts", []):
            if part.get("mimeType", "").startswith(("text/", "multipart/")):
                text = _extract_text(part) if target == "text/plain" or part.get("mimeType") != "text/plain" else ""
                if text:
                    return text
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


def send_draft(draft_id: str, user_id: str | None = None) -> dict:
    """Dipanggil tombol Kirim di bot (tanpa LLM); tool AI tidak bisa mengirim langsung."""
    return _api("POST", "/drafts/send", body={"id": draft_id}, user_id=user_id) or {}


def discard_draft(draft_id: str, user_id: str | None = None) -> None:
    _api("DELETE", f"/drafts/{quote(draft_id, safe='')}", user_id=user_id)


@tool(
    "gmail",
    "Kelola Gmail: list, read, draft (buat/edit), atau delete (ke Trash). "
    "Tidak bisa mengirim langsung: draft otomatis memunculkan tombol Kirim/Batal ke user, jadi cukup beri tahu user untuk menekan tombol.",
    {
        "action": {"type": "string", "enum": ["list", "read", "draft", "delete"]},
        "query": {"type": "string", "description": "Query Gmail, misal 'after:2026/12/01 before:2026/12/12', 'is:unread', 'from:hr@x.com' (untuk list)"},
        "limit": {"type": "integer", "description": "Jumlah maksimal email, default 10, maks 20 (untuk list)"},
        "message_id": {"type": "string", "description": "ID email (untuk read, delete)"},
        "draft_id": {"type": "string", "description": "ID draft (opsional, untuk mengedit draft yang ada)"},
        "to": {"type": "string", "description": "Email penerima (untuk draft)"},
        "subject": {"type": "string", "description": "Subjek email (untuk draft)"},
        "body": {"type": "string", "description": "Isi teks email (untuk draft)"},
    },
    ["action"],
)
def _gmail(args, pending_actions):
    action = args["action"]
    scopes = get_tool_context().get("scopes")
    if scopes is not None:
        if action == "draft" and not (
            "https://www.googleapis.com/auth/gmail.compose" in scopes
            or "https://www.googleapis.com/auth/gmail.modify" in scopes
        ):
            return {"error": "Izin Gmail hanya baca saja. Kirim /login dan pilih Akses Penuh untuk membuat draft."}
        if action == "delete" and "https://www.googleapis.com/auth/gmail.modify" not in scopes:
            return {"error": "Izin Gmail tidak mencakup hapus email. Kirim /login dan pilih Akses Penuh."}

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
        draft_id = res.get("id")
        pending_actions.append({
            "label": f"Kirim email?\nKe: {args['to']}\nSubjek: {args['subject']}\n\n{args['body'][:500]}",
            "buttons": [("📤 Kirim", f"send:{draft_id}"), ("🗑 Batal", f"drop:{draft_id}")],
        })
        return {"ok": True, "draft_id": draft_id, "note": "Tombol Kirim/Batal dikirim ke user. Jangan kirim sendiri, tunggu user."}

    if action == "delete":
        if err := _require(args, "message_id"):
            return {"error": err}
        _api("POST", f"/messages/{quote(args['message_id'], safe='')}/trash")
        return {"ok": True, "trashed": args["message_id"]}

    return {"error": f"Action {action} tidak dikenal"}
