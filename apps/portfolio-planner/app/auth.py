from __future__ import annotations

from typing import Any

from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import Settings

SESSION_COOKIE = "portfolio_planner_session"
SESSION_MAX_AGE = 14 * 24 * 3600


class AuthError(Exception):
    pass


class TokenSigner:
    def __init__(self, secret_key: str) -> None:
        self._session = URLSafeTimedSerializer(secret_key, salt="portfolio-planner-session-v1")

    def sign_session(self, user_id: str, email: str, role: str) -> str:
        return self._session.dumps({"uid": user_id, "email": email, "role": role})

    def verify_session(self, token: str) -> dict[str, Any] | None:
        try:
            data = self._session.loads(token, max_age=SESSION_MAX_AGE)
            if isinstance(data, dict) and data.get("uid") and data.get("email"):
                return data
        except (BadSignature, SignatureExpired):
            return None
        return None


def verify_google_credential(credential: str, settings: Settings) -> dict[str, str]:
    if not settings.google_oauth_client_id:
        raise AuthError("Google Sign-In is not configured on this server yet.")
    try:
        info = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            settings.google_oauth_client_id,
        )
    except Exception as exc:
        raise AuthError("Invalid or expired Google Sign-In token.") from exc

    if info.get("email_verified") is not True:
        raise AuthError("Google account email is not verified.")

    email = str(info.get("email") or "").strip().lower()
    role = settings.role_for_email(email)
    if not role:
        raise AuthError("This Google account is not on the allowlist.")

    return {
        "email": email,
        "name": str(info.get("name") or email.split("@")[0]).strip(),
        "picture": str(info.get("picture") or "").strip(),
        "role": role,
    }
