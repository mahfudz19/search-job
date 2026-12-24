import base64
import hashlib
import hmac
import json
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from cryptography.fernet import Fernet

from db.users import get_google_refresh_token

SCOPE_READ = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/documents.readonly",
    "https://www.googleapis.com/auth/presentations.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
]

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/presentations",
    "https://www.googleapis.com/auth/userinfo.email",
]

SCOPE_PRESETS = {
    "read": SCOPE_READ,
    "full": SCOPES,
}

_G = "https://www.googleapis.com/auth/"
# layanan -> (scope baca, scope tulis); scope tulis juga cukup untuk baca
SERVICE_SCOPES = {
    "gmail": ("gmail.readonly", "gmail.modify"),
    "calendar": ("calendar.readonly", "calendar.events"),
    "drive": ("drive.readonly", "drive"),
    "sheets": ("spreadsheets.readonly", "spreadsheets"),
    "docs": ("documents.readonly", "documents"),
    "slides": ("presentations.readonly", "presentations"),
}
SERVICE_LABELS = {"gmail": "Gmail", "calendar": "Calendar", "drive": "Drive", "sheets": "Sheets", "docs": "Docs", "slides": "Slides"}

def has_access(scopes: list[str] | None, service: str, write: bool = False) -> bool:
    read_scope, write_scope = SERVICE_SCOPES[service]
    have = set(scopes or [])
    return _G + write_scope in have or (not write and _G + read_scope in have)

_TOKEN_CACHE: dict[str, tuple[str, float]] = {}


def _enc_key() -> bytes:
    key = os.environ.get("TOKEN_ENC_KEY", "").strip()
    if not key:
        raise RuntimeError("TOKEN_ENC_KEY belum diatur di .env")
    return key.encode()


def encrypt_token(token: str) -> str:
    return Fernet(_enc_key()).encrypt(token.encode()).decode()


def decrypt_token(token_enc: str) -> str:
    return Fernet(_enc_key()).decrypt(token_enc.encode()).decode()


def make_state(user_id: str, ttl_seconds: int = 600) -> str:
    payload = f"{user_id}:{int(time.time()) + ttl_seconds}"
    sig = hmac.new(_enc_key(), payload.encode(), hashlib.sha256).hexdigest()
    raw = f"{payload}:{sig}".encode()
    return base64.urlsafe_b64encode(raw).decode()


def verify_state(state: str) -> str | None:
    try:
        raw = base64.b64decode(state.encode(), altchars=b"-_", validate=True).decode()
        user_id, exp_str, sig = raw.rsplit(":", 2)
        payload = f"{user_id}:{exp_str}"
        expected = hmac.new(_enc_key(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        if int(exp_str) < time.time():
            return None
        return user_id
    except Exception:
        return None


def build_auth_url(user_id: str, preset: str = "full") -> str:
    redirect_uri = os.environ.get("OAUTH_REDIRECT_URI", "").strip()
    if not redirect_uri:
        raise RuntimeError("OAUTH_REDIRECT_URI belum diatur di .env")
    scopes = SCOPE_PRESETS.get(preset, SCOPES)
    params = urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "access_type": "offline",
        "prompt": "consent",
        "state": make_state(user_id),
    })
    return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"


def exchange_code(code: str) -> dict:
    redirect_uri = os.environ.get("OAUTH_REDIRECT_URI", "").strip()
    data = urlencode({
        "code": code,
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode()
    req = Request("https://oauth2.googleapis.com/token", data=data, method="POST")
    try:
        with urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())
    except HTTPError as e:
        raise RuntimeError(f"OAuth token error {e.code}: {e.read().decode(errors='ignore')}")


def get_user_email(access_token: str) -> str:
    req = Request(
        "https://www.googleapis.com/oauth2/v2/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read()).get("email", "")


def revoke_token(token: str) -> bool:
    data = urlencode({"token": token}).encode()
    req = Request("https://oauth2.googleapis.com/revoke", data=data, method="POST")
    try:
        with urlopen(req, timeout=10):
            return True
    except HTTPError:
        return False


def clear_token_cache(user_id: str) -> None:
    _TOKEN_CACHE.pop(user_id, None)


def get_access_token(user_id: str | None = None) -> str:
    cache_key = user_id or "__env__"
    cached = _TOKEN_CACHE.get(cache_key)
    if cached and time.time() < cached[1]:
        return cached[0]

    if user_id:
        enc = get_google_refresh_token(user_id)
        if not enc:
            raise RuntimeError("Akun Google belum terhubung. Kirim /login untuk menghubungkan akun Google kamu.")
        refresh_token = decrypt_token(enc)
    else:
        refresh_token = os.environ.get("GOOGLE_REFRESH_TOKEN", "").strip()
        if not refresh_token:
            raise RuntimeError("GOOGLE_REFRESH_TOKEN belum diatur.")

    data = urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }).encode()
    req = Request("https://oauth2.googleapis.com/token", data=data, method="POST")
    try:
        with urlopen(req, timeout=10) as resp:
            res = json.loads(resp.read())
    except HTTPError as e:
        if e.code == 400 and user_id:
            _TOKEN_CACHE.pop(cache_key, None)
            raise RuntimeError("Sesi Google kedaluwarsa atau dicabut. Kirim /login untuk menghubungkan ulang.")
        raise RuntimeError(f"Google OAuth {e.code}: {e.read().decode(errors='ignore')}")

    token = res["access_token"]
    _TOKEN_CACHE[cache_key] = (token, time.time() + res.get("expires_in", 3600) - 60)
    return token
