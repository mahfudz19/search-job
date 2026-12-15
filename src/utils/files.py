import base64
import io
import mimetypes
import os
import zipfile
from xml.etree import ElementTree

import httpx
from pypdf import PdfReader
from openpyxl import load_workbook

MAX_DOC_CHARS = 12_000
MAX_XLSX_ROWS = 300
AUDIO_EXT = {"ogg", "oga", "mp3", "wav", "m4a", "mp4"}
IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "gif"}
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

def ext_of(name: str) -> str:
    return name.lower().rsplit(".", 1)[-1] if "." in name else ""

def is_image(name: str, mime: str) -> bool:
    return mime.startswith("image/") or ext_of(name) in IMAGE_EXT

def is_audio(name: str, mime: str) -> bool:
    return mime.startswith("audio/") or ext_of(name) in AUDIO_EXT

def _pdf_text(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    # ponytail: hanya bisa buka PDF tanpa password; PDF user-password ditolak
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("PDF terkunci password")
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    if not text.strip():
        # ponytail: PDF scan (tanpa teks) belum di-OCR. skipped: OCR, add when scan sering dikirim.
        raise ValueError("PDF tanpa teks (kemungkinan hasil scan)")
    return text

def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    return "\n".join(
        "".join(t.text or "" for t in p.iter(f"{W_NS}t")) for p in root.iter(f"{W_NS}p")
    )

def _xlsx_text(data: bytes) -> str:
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    lines = []
    for ws in wb.worksheets:
        lines.append(f"## {ws.title}")
        rows = (r for r in ws.iter_rows(values_only=True) if any(c is not None for c in r))
        for i, row in enumerate(rows):
            if i >= MAX_XLSX_ROWS:
                lines.append(f"... (sisa baris dipotong, maks {MAX_XLSX_ROWS} per sheet)")
                break
            lines.append(", ".join("" if c is None else str(c) for c in row))
    return "\n".join(lines)

def extract_text(data: bytes, name: str) -> str:
    ext = ext_of(name)
    if ext == "pdf":
        text = _pdf_text(data)
    elif ext == "docx":
        text = _docx_text(data)
    elif ext == "xlsx":
        text = _xlsx_text(data)
    elif ext in ("csv", "txt", "md"):
        text = data.decode("utf-8-sig", errors="replace")
    else:
        raise ValueError(f"format .{ext or '?'} belum didukung")
    if len(text) > MAX_DOC_CHARS:
        text = text[:MAX_DOC_CHARS] + "\n... (dipotong)"
    return text

async def transcribe(data: bytes, name: str, mime: str) -> str:
    # ponytail: STT_BASE_URL (stt-whisper langsung) dipakai jika diset, selain itu lewat 9router. skipped: chunking audio panjang, add when voice note > 1 menit sering.
    model = os.environ.get("AI_STT_MODEL")
    if not model:
        raise ValueError("AI_STT_MODEL belum diset di env")
    base = (os.environ.get("STT_BASE_URL") or os.environ["AI_BASE_URL"]).rstrip("/")
    key = os.environ.get("STT_API_KEY") or os.environ["AI_API_KEY"]
    url = (base if base.endswith("/v1") else base + "/v1") + "/audio/transcriptions"
    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {key}"},
            data={"model": model},
            files={"file": (name, data, mime)},
        )
    if resp.is_error:
        raise ValueError(f"STT gagal {resp.status_code}: {resp.text[:200]}")
    return resp.json()["text"]

async def to_content(data: bytes, name: str, mime: str, caption: str = "") -> str | list[dict]:
    """Ubah file Telegram jadi input AI: blok gambar (list) atau teks."""
    mime = mime or mimetypes.guess_type(name)[0] or "application/octet-stream"
    if is_image(name, mime):
        media = mime if mime.startswith("image/") else mimetypes.guess_type(name)[0] or "image/jpeg"
        return [
            {"type": "image", "source": {"type": "base64", "media_type": media,
                                         "data": base64.b64encode(data).decode()}},
            {"type": "text", "text": caption or "Jelaskan isi gambar ini."},
        ]
    if is_audio(name, mime):
        text = await transcribe(data, name, mime)
        return f"[Transkrip voice note]\n{text}\n\n{caption}".strip()
    return f"[Isi file {name}]\n{extract_text(data, name)}\n\n{caption}".strip()
