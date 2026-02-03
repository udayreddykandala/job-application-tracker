# backend/auth.py
from __future__ import annotations
import os
from typing import Optional
import jwt

# Same secret you set in .env (JWT_SECRET=...)
JWT_SECRET = os.environ.get("JWT_SECRET", "change-this-to-a-long-random-secret")
JWT_ALG = "HS256"

def _strip_bearer(token_header: str) -> str:
    return (token_header or "").replace("Bearer ", "").strip()

def get_email_from_auth_header(token_header: str) -> Optional[str]:
    """
    Extract and verify our app's session JWT from the Authorization header.
    Returns the user's email (JWT 'sub') if valid, else None.
    """
    token = _strip_bearer(token_header)
    if not token:
        return None
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
        return payload.get("sub")
    except Exception:
        return None

def verify_token(token_header: str) -> bool:
    """Returns True if the Authorization header contains a valid session JWT."""
    return get_email_from_auth_header(token_header) is not None
