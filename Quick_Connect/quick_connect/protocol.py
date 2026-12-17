"""Session ID / password helpers and JSON frames."""

from __future__ import annotations

import json
import secrets
import string
from dataclasses import dataclass

SESSION_DIGITS = 9
PASSWORD_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PASSWORD_LEN = 6


def new_session_id() -> str:
    # 9-digit, never leading zero — matches IDs like 407897315.
    first = secrets.choice("123456789")
    rest = "".join(secrets.choice(string.digits) for _ in range(SESSION_DIGITS - 1))
    return first + rest


def new_password() -> str:
    return "".join(secrets.choice(PASSWORD_CHARS) for _ in range(PASSWORD_LEN))


def normalize_session_id(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def normalize_password(value: str) -> str:
    return (value or "").strip().upper().replace(" ", "")


@dataclass(frozen=True)
class Credentials:
    session_id: str
    password: str

    @classmethod
    def generate(cls) -> "Credentials":
        return cls(new_session_id(), new_password())


def dumps(message: dict) -> str:
    return json.dumps(message, separators=(",", ":"))


def loads(raw: str | bytes) -> dict:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("frame is not an object")
    return data
