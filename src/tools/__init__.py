import json

TOOLS: list[dict] = []
_HANDLERS = {}


def tool(name: str, description: str, properties: dict | None = None, required: list[str] | None = None):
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
        return fn
    return register


def run_tool(name: str, args: dict, pending_actions: list) -> str:
    handler = _HANDLERS.get(name)
    if handler is None:
        return _dump({"error": f"Tool {name} tidak dikenal"})
    try:
        return _dump(handler(args, pending_actions))
    except Exception as e:
        return _dump({"error": f"{type(e).__name__}: {e}"})


def _dump(data) -> str:
    return json.dumps(data, default=str, ensure_ascii=False)

# import di akhir: modul tool butuh `tool` yang sudah terdefinisi di atas
from tools import persona, jobs, calendar, email  # noqa: E402,F401
