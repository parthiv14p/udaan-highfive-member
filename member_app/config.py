from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("MEMBER_DATA_DIR", "").strip() or str(BASE_DIR)).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "udaan_member.db"
UPLOAD_DIR = DATA_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"
KEY_FILE = DATA_DIR / ".secret_key"

ALLOWED_IMAGE_EXTS = {"png", "jpg", "jpeg", "webp"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def load_or_create_secret_key() -> str:
    env_key = os.environ.get("MEMBER_SECRET_KEY", "").strip()
    if env_key:
        return env_key
    if not KEY_FILE.exists():
        KEY_FILE.write_text(secrets.token_hex(32), encoding="utf-8")
    return KEY_FILE.read_text(encoding="utf-8").strip()


def normalize_phone_last10(raw: str) -> str:
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) > 10 and digits.startswith("0"):
        digits = digits.lstrip("0")
    return digits[-10:] if len(digits) >= 10 else digits
