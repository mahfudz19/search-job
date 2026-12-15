import json
from typing import Any, Optional


def _to_dict(response: Any) -> Optional[dict]:
    if hasattr(response, "model_dump"):
        return response.model_dump()
    if isinstance(response, str):
        try:
            data = json.loads(response)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None
    if isinstance(response, dict):
        return response
    return None


def extract_ai_response(response: Any) -> Optional[str]:
    """
    Mengekstrak teks respons AI dari objek Pydantic SDK, dict, atau JSON string
    (format OpenAI maupun Anthropic).
    """
    if isinstance(response, str):
        try:
            data = json.loads(response)
        except json.JSONDecodeError:
            return response
    else:
        data = _to_dict(response)
    if not isinstance(data, dict):
        return None

    # --- Ekstraksi Format OpenAI (choices[0].message.content) ---
    choices = data.get("choices")
    if isinstance(choices, list) and len(choices) > 0:
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content

    # --- Ekstraksi Format Anthropic (content -> blok dengan type == 'text') ---
    content_blocks = data.get("content")
    if isinstance(content_blocks, list):
        text_parts = [
            block.get("text", "")
            for block in content_blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        if text_parts:
            return "".join(text_parts)

    return None


def extract_ai_usage(response: Any, req_chars: int = 0, out_chars: int = 0) -> tuple[int, int]:
    """Ambil (input_tokens, output_tokens) dari format Anthropic/OpenAI, atau estimasi jika kosong."""
    data = _to_dict(response) or {}
    usage = data.get("usage") or {}
    inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    # ponytail: proxy mengembalikan usage={}, estimasi ~4 char/token; pakai usage asli jika tersedia
    if inp == 0 and req_chars > 0:
        inp = max(req_chars // 4, 1)
    if out == 0 and out_chars > 0:
        out = max(out_chars // 4, 1)
    return inp, out


def print_ai_response(response: Any) -> None:
    """
    Mencari teks respons AI dari berbagai tipe respons dan mencetaknya ke terminal.
    """
    text = extract_ai_response(response)
    if text is not None:
        print(text)
    elif hasattr(response, "model_dump_json"):
        print("Teks respons AI tidak ditemukan. Berikut adalah representasi JSON dari respons:")
        print(response.model_dump_json(indent=2))
    else:
        print("Teks respons AI tidak ditemukan. Berikut adalah representasi respons:")
        print(response)


# --- Contoh Penggunaan ---
if __name__ == "__main__":
    respon_1 = {
        "id": "chatcmpl-HjQSa5mqC5yA694P_ZSs-Ao",
        "model": "gemini-4-hydrogen",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "Halo! Ada yang bisa saya bantu?",
                },
                "finish_reason": "stop",
            }
        ],
    }

    respon_2 = {
        "id": "msg_011ChfypiKDPrHocpnPdRnMq",
        "model": "claude-haiku-5-5",
        "type": "message",
        "content": [
            {
                "signature": "CAQSwAY...",
                "thinking": "",
                "type": "thinking",
            },
            {
                "citations": None,
                "text": "Halo!",
                "type": "text",
            },
        ],
    }

    print_ai_response(respon_1)  # Output: Halo! Ada yang bisa saya bantu?
    print_ai_response(respon_2)  # Output: Halo!