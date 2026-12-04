import json
from typing import Any, Optional


def extract_ai_response(response: Any) -> Optional[str]:
    """
    Mengekstrak teks respons AI dari objek Pydantic SDK, dict, atau JSON string
    (format OpenAI maupun Anthropic).
    """
    # 1. Konversi objek Pydantic (OpenAI/Anthropic SDK) ke dict
    if hasattr(response, "model_dump"):
        data = response.model_dump()
    # 2. Konversi jika masih berupa JSON string mentah
    elif isinstance(response, str):
        try:
            data = json.loads(response)
        except json.JSONDecodeError:
            return response
    # 3. Gunakan langsung jika sudah dict
    elif isinstance(response, dict):
        data = response
    else:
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