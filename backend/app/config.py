"""Application settings, loaded once at startup.

The most important rule lives here: TEST_MODE.

* It is read ONLY at process start, from the environment / the .env file.
  No API route reads it from a request and no route can change it.
* It defaults to ON when missing, empty or unrecognised (fail safe).
* Setting it to false does not enable real sending. This build never sends to
  real recipients, so `send_block_reason` simply reports that sending is off.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Mapping, Optional

from dotenv import load_dotenv

# coldmail/backend/app/config.py -> parents[2] is the project root (coldmail/)
PROJECT_ROOT = Path(__file__).resolve().parents[2]

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def parse_test_mode(raw: Optional[str]) -> tuple[bool, Optional[str]]:
    """Return (test_mode, warning). Anything unclear means ON."""
    if raw is None or raw.strip() == "":
        return True, None
    value = raw.strip().lower()
    if value in _TRUE:
        return True, None
    if value in _FALSE:
        return False, None
    return True, f"TEST_MODE={raw!r} is not recognised, so it stays ON."


def looks_like_email(value: str) -> bool:
    return bool(_EMAIL_RE.match(value.strip()))


def resolve_database_url(url: str) -> str:
    """Make relative sqlite file paths relative to the project root, so the app
    behaves the same whichever folder it is started from."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        return url
    path = url[len(prefix):]
    if path in ("", ":memory:") or Path(path).is_absolute():
        return url
    return f"{prefix}{(PROJECT_ROOT / path).as_posix()}"


@dataclass(frozen=True)
class Settings:
    test_mode: bool
    test_recipient: str
    database_url: str
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_app_password: str = field(default="", repr=False)
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    warnings: tuple[str, ...] = ()

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_username and self.smtp_app_password)

    @property
    def send_block_reason(self) -> Optional[str]:
        """None if a test send is possible, otherwise a human-readable reason."""
        if not self.test_mode:
            return ("TEST_MODE is off. This build never sends to real recipients, "
                    "so sending is disabled.")
        if not looks_like_email(self.test_recipient):
            return "TEST_RECIPIENT is missing or not a valid email address."
        if not self.smtp_configured:
            return "SMTP_USERNAME / SMTP_APP_PASSWORD are not set."
        return None

    def public_dict(self) -> dict:
        """Safe-to-expose view for the UI. Never includes secrets."""
        return {
            "test_mode": self.test_mode,
            "test_recipient_configured": bool(self.test_mode and looks_like_email(self.test_recipient)),
            "send_possible": self.send_block_reason is None,
            "send_block_reason": self.send_block_reason,
            "smtp_configured": self.smtp_configured,
            "warnings": list(self.warnings),
        }


def load_settings(env: Mapping[str, str]) -> Settings:
    """Build Settings from a mapping (os.environ in production, a dict in tests)."""
    test_mode, warning = parse_test_mode(env.get("TEST_MODE"))
    warnings = [warning] if warning else []

    try:
        smtp_port = int(env.get("SMTP_PORT", "587") or "587")
    except ValueError:
        smtp_port = 587
        warnings.append("SMTP_PORT is not a number, using 587.")

    default_db = f"sqlite:///{(PROJECT_ROOT / 'data' / 'app.db').as_posix()}"
    origins = tuple(
        o.strip()
        for o in (env.get("CORS_ORIGINS") or "http://localhost:5173,http://127.0.0.1:5173").split(",")
        if o.strip()
    )

    return Settings(
        test_mode=test_mode,
        test_recipient=(env.get("TEST_RECIPIENT") or "").strip(),
        database_url=resolve_database_url(env.get("DATABASE_URL") or default_db),
        smtp_host=(env.get("SMTP_HOST") or "smtp.gmail.com").strip(),
        smtp_port=smtp_port,
        smtp_username=(env.get("SMTP_USERNAME") or "").strip(),
        # Google shows app passwords as "abcd efgh ijkl mnop"; strip the spaces.
        smtp_app_password=(env.get("SMTP_APP_PASSWORD") or "").replace(" ", ""),
        cors_origins=origins,
        warnings=tuple(warnings),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    # Real environment variables win over the .env file (override=False).
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    return load_settings(os.environ)

