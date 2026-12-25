import copy
import json
from contextvars import ContextVar

TOOLS: list[dict] = []
_HANDLERS = {}
_TOOL_ROLES: dict[str, tuple[str, ...] | None] = {}
_TOOL_CTX: ContextVar[dict] = ContextVar("tool_ctx", default={})


def get_tool_context() -> dict:
    return _TOOL_CTX.get()


def tool(
    name: str,
    description: str,
    properties: dict | None = None,
    required: list[str] | None = None,
    roles: tuple[str, ...] | None = None,
):
    """Daftarkan fungsi sebagai tool AI: schema masuk TOOLS, fungsi masuk _HANDLERS."""
    def register(fn):
        TOOLS.append({
            "name": name,
            "description": description,
            "input_schema": {
                "type": "object",
                "properties": properties or {},
                **({"required": required} if required else {}),
            },
        })
        _HANDLERS[name] = fn
        _TOOL_ROLES[name] = roles
        return fn
    return register


def require_scope(pending_actions: list, service: str, write: bool = False) -> dict | None:
    """Cek izin Google sebelum memanggil API. Jika kurang: kirim tombol login & hentikan agent (tanpa putaran AI lagi)."""
    from utils.google_oauth import SERVICE_LABELS, has_access

    scopes = get_tool_context().get("scopes")
    if scopes is None or has_access(scopes, service, write):
        return None
    name = SERVICE_LABELS[service]
    buttons = [("✏️ Akses Penuh", "glogin:full")] if write else [("🔒 Baca Saja", "glogin:read"), ("✏️ Akses Penuh", "glogin:full")]
    pending_actions.append({
        "label": f"Pilih akses untuk login ulang ({name}):",
        "buttons": buttons,
        "reply": f"Izin Google {name} belum diberikan. Login ulang dulu lewat tombol di bawah.",
    })
    return {"error": f"Izin {name} belum ada. Tombol login sudah dikirim ke user. Jangan panggil tool lagi."}

def _filter_google_tool(tool_def: dict, scopes: set[str]) -> dict | None:
    name = tool_def["name"]
    if name == "gmail":
        can_read = bool(scopes & {
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.modify",
        })
        if not can_read:
            return None
        actions = ["list", "read"]
        if "https://www.googleapis.com/auth/gmail.compose" in scopes or "https://www.googleapis.com/auth/gmail.modify" in scopes:
            actions.append("draft")
        if "https://www.googleapis.com/auth/gmail.modify" in scopes:
            actions.append("delete")
    elif name == "calendar":
        can_write = "https://www.googleapis.com/auth/calendar.events" in scopes
        can_read = can_write or "https://www.googleapis.com/auth/calendar.readonly" in scopes
        if not can_read:
            return None
        actions = ["list", "create", "delete"] if can_write else ["list"]
    else:
        return tool_def

    schema = copy.deepcopy(tool_def)
    schema["input_schema"]["properties"]["action"]["enum"] = actions
    return schema


def get_tools(role: str | None = None, scopes: list[str] | None = None) -> list[dict]:
    scope_set = set(scopes) if scopes is not None else None
    result = []
    for t in TOOLS:
        allowed_roles = _TOOL_ROLES.get(t["name"])
        if allowed_roles is not None and (role is None or role not in allowed_roles):
            continue
        if scope_set is not None:
            t = _filter_google_tool(t, scope_set)
            if t is None:
                continue
        result.append(t)
    return result


def run_tool(
    name: str,
    args: dict,
    pending_actions: list,
    role: str | None = None,
    user_id: str | None = None,
    scopes: list[str] | None = None,
    chat_id: int | None = None,
) -> str:
    handler = _HANDLERS.get(name)
    if handler is None:
        return _dump({"error": f"Tool {name} tidak dikenal"})
    allowed_roles = _TOOL_ROLES.get(name)
    if allowed_roles is not None and (role is None or role not in allowed_roles):
        return _dump({"error": "Akses ditolak: tool ini khusus admin"})
    token = _TOOL_CTX.set({"role": role, "user_id": user_id, "scopes": scopes, "chat_id": chat_id})
    try:
        res = handler(args, pending_actions)
        if res is None:
            res = {"found": False, "note": "Data kosong atau tidak ditemukan."}
        return _dump(res)
    except Exception as e:
        return _dump({"error": f"{type(e).__name__}: {e}"})
    finally:
        _TOOL_CTX.reset(token)


def _dump(data) -> str:
    return json.dumps(data, default=str, ensure_ascii=False)

# import di akhir: modul tool butuh `tool` yang sudah terdefinisi di atas
from tools import persona, calendar, email, email_finance, schedule, users, profile, finance, export, job
