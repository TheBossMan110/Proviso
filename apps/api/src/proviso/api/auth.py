"""Who is asking.

The customer id that the agent and the skills act for comes from the session token and from
nowhere else: not from the message, not from the router. Sessions are short-lived HS256 JWTs.
Sign-in is GitHub OAuth (with a state token bound to a browser cookie against CSRF) or, in
demo mode, a one-click persona.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import jwt
from pydantic import BaseModel, ValidationError

from proviso.config import Settings

Role = Literal["customer", "operator"]
SESSION_TTL = timedelta(hours=12)
STATE_TTL = timedelta(minutes=10)


class AuthError(Exception):
    pass


class Principal(BaseModel):
    user_id: str
    role: Role
    customer_id: str | None
    name: str
    login: str
    avatar_url: str | None = None


def jwt_secret(settings: Settings) -> str:
    """The configured secret, or (for local runs) one generated once and kept on disk."""
    if settings.proviso_jwt_secret is not None:
        value = settings.proviso_jwt_secret.get_secret_value().strip()
        if len(value) < 32:
            raise ValueError("PROVISO_JWT_SECRET must be at least 32 characters")
        return value
    path = Path(settings.proviso_data_dir) / "jwt_secret"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_urlsafe(48)
    path.write_text(value, encoding="utf-8")
    return value


class Tokens:
    def __init__(self, secret: str) -> None:
        self._secret = secret

    def _encode(self, claims: dict[str, Any], ttl: timedelta) -> str:
        now = datetime.now(UTC)
        return jwt.encode({**claims, "iat": now, "exp": now + ttl}, self._secret, "HS256")

    def _decode(self, token: str, audience: str) -> dict[str, Any]:
        try:
            claims: dict[str, Any] = jwt.decode(
                token, self._secret, algorithms=["HS256"], audience=audience
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"invalid token: {exc}") from None
        return claims

    def session(self, principal: Principal) -> str:
        return self._encode(
            {"aud": "session", "sub": principal.user_id, **principal.model_dump()}, SESSION_TTL
        )

    def read_session(self, token: str) -> Principal:
        claims = self._decode(token, "session")
        try:
            return Principal.model_validate(claims)
        except ValidationError:
            raise AuthError("malformed session") from None

    def oauth_state(self, nonce: str, next_path: str) -> str:
        return self._encode({"aud": "oauth-state", "nonce": nonce, "next": next_path}, STATE_TTL)

    def read_oauth_state(self, token: str, nonce: str | None) -> str:
        claims = self._decode(token, "oauth-state")
        if not nonce or not secrets.compare_digest(str(claims.get("nonce")), nonce):
            raise AuthError("sign-in state does not match this browser")
        next_path = str(claims.get("next") or "/")
        return safe_next(next_path)


def safe_next(path: str) -> str:
    """Only same-site relative paths, so the redirect cannot be pointed elsewhere."""
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    return path


class GitHubProfile(BaseModel):
    id: int
    login: str
    name: str
    email: str | None
    avatar_url: str | None


class GitHubOAuth:
    AUTHORIZE = "https://github.com/login/oauth/authorize"
    TOKEN = "https://github.com/login/oauth/access_token"
    API = "https://api.github.com"

    def __init__(self, client_id: str, client_secret: str, redirect_uri: str) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self.redirect_uri = redirect_uri

    def authorize_url(self, state: str) -> str:
        query = urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": self.redirect_uri,
                "scope": "read:user user:email",
                "state": state,
                "allow_signup": "true",
            }
        )
        return f"{self.AUTHORIZE}?{query}"

    async def profile(self, code: str) -> GitHubProfile:
        async with httpx.AsyncClient(timeout=15) as http:
            response = await http.post(
                self.TOKEN,
                headers={"Accept": "application/json"},
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                },
            )
            token = response.json().get("access_token") if response.is_success else None
            if not token:
                raise AuthError("GitHub did not accept the sign-in code")
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            }
            user = (await http.get(f"{self.API}/user", headers=headers)).json()
            emails = await http.get(f"{self.API}/user/emails", headers=headers)
        email = user.get("email")
        if emails.is_success:
            verified = [e for e in emails.json() if e.get("verified")]
            primary = [e for e in verified if e.get("primary")]
            chosen = (primary or verified or [{}])[0].get("email")
            email = chosen or email
        if "id" not in user or "login" not in user:
            raise AuthError("GitHub returned no profile")
        return GitHubProfile(
            id=int(user["id"]),
            login=str(user["login"]),
            name=str(user.get("name") or user["login"]),
            email=email,
            avatar_url=user.get("avatar_url"),
        )
