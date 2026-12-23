from __future__ import annotations

import hmac
from typing import Any

from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE = "wake_hub_session"
SESSION_MAX_AGE = 14 * 24 * 3600


class AuthError(Exception):
    pass


class SessionSigner:
    def __init__(self, secret_key: str) -> None:
        self._session = URLSafeTimedSerializer(secret_key, salt="wake-hub-session-v1")

    def sign_session(self, email: str, name: str, picture: str = "") -> str:
        return self._session.dumps({"email": email, "name": name, "picture": picture})

    def verify_session(self, token: str) -> dict[str, str] | None:
        try:
            data = self._session.loads(token, max_age=SESSION_MAX_AGE)
            if isinstance(data, dict) and isinstance(data.get("email"), str) and data["email"]:
                return {
                    "email": data["email"].strip().lower(),
                    "name": str(data.get("name") or data["email"].split("@")[0]).strip(),
                    "picture": str(data.get("picture") or "").strip(),
                }
        except (BadSignature, SignatureExpired):
            return None
        return None


def verify_google_credential(credential: str, client_id: str) -> dict[str, str]:
    if not client_id:
        raise AuthError("Google Sign-In is not configured on this server.")
    try:
        info: dict[str, Any] = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            client_id,
        )
    except Exception as exc:
        raise AuthError("Invalid or expired Google Sign-In token.") from exc

    if info.get("email_verified") is not True:
        raise AuthError("Google account email is not verified.")

    email = str(info.get("email") or "").strip().lower()
    if not email:
        raise AuthError("Google account did not provide an email address.")

    return {
        "email": email,
        "name": str(info.get("name") or email.split("@")[0]).strip(),
        "picture": str(info.get("picture") or "").strip(),
    }


def verify_sync_token(auth_header: str | None, expected_token: str) -> bool:
    if not expected_token or not auth_header:
        return False
    prefix = "Bearer "
    if not auth_header.startswith(prefix):
        return False
    provided = auth_header[len(prefix) :].strip()
    if not provided:
        return False
    return hmac.compare_digest(provided, expected_token)
