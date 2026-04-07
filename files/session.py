"""
session.py  –  Lightweight server-side session store (in-memory).
For production, swap the dict for Redis or a signed cookie.
"""
import secrets
import time
from typing import Optional

# { session_token: {"uid": str, "name": str, "created_at": float} }
_sessions: dict[str, dict] = {}

SESSION_TTL = 60 * 60 * 8  # 8 hours


def create_session(uid: str, name: str) -> str:
    token = secrets.token_hex(32)
    _sessions[token] = {"uid": uid, "name": name, "created_at": time.time()}
    return token


def get_session(token: str) -> Optional[dict]:
    s = _sessions.get(token)
    if s is None:
        return None
    if time.time() - s["created_at"] > SESSION_TTL:
        del _sessions[token]
        return None
    return s


def delete_session(token: str):
    _sessions.pop(token, None)
