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


def get_tools(role: str | None = None) -> list[dict]:
    return [
        t for t in TOOLS
        if _TOOL_ROLES.get(t["name"]) is None or (role is not None and role in _TOOL_ROLES[t["name"]])
    ]


def run_tool(
    name: str,
    args: dict,
    pending_actions: list,
    role: str | None = None,
    user_id: str | None = None,
) -> str:
    handler = _HANDLERS.get(name)
    if handler is None:
        return _dump({"error": f"Tool {name} tidak dikenal"})
    allowed_roles = _TOOL_ROLES.get(name)
    if allowed_roles is not None and (role is None or role not in allowed_roles):
        return _dump({"error": "Akses ditolak: tool ini khusus admin"})
    token = _TOOL_CTX.set({"role": role, "user_id": user_id})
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
from tools import persona, jobs, calendar, email, schedule, users
