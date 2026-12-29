"""Server-side browser binding for the PDLC Central Auth application."""

import base64
import hashlib
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import HTTPException
from starlette.requests import HTTPConnection
from starlette.responses import RedirectResponse, Response


APPLICATION = "gpt-researcher"
MOUNT = "/research"
CALLBACK = MOUNT + "/sso/callback"


def required_origin(name: str) -> str:
    value = os.environ.get(name, "").rstrip("/")
    url = urlsplit(value)
    if (
        url.scheme not in {"https", "http"}
        or not url.netloc
        or url.path
        or url.query
        or url.fragment
        or url.username
        or url.password
    ):
        raise RuntimeError(f"{name} must be an HTTP origin")
    return value


@dataclass(frozen=True)
class BrowserSession:
    token: str
    deadline: float


@dataclass(frozen=True)
class Admission:
    name: str
    subject: str
    applications: frozenset[str]
    admin: bool
    deadline: float


class CentralAuth:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.origin = required_origin("PDLC_PUBLIC_ORIGIN")
        self.issuer = required_origin("PDLC_AUTH_ISSUER")
        self.auth_origin = required_origin("PDLC_AUTH_INTERNAL_ORIGIN")
        self.secure = self.origin.startswith("https:")
        for value in (self.origin, self.issuer):
            if not value.startswith("https:") and urlsplit(value).hostname not in {"localhost", "127.0.0.1"}:
                raise RuntimeError("PDLC browser origins must use HTTPS outside local development")
        cookie_prefix = "__Secure-" if self.secure else ""
        self.session_cookie = cookie_prefix + "gptr-session"
        self.state_cookie = cookie_prefix + "gptr-oidc"
        self.transactions: dict[str, tuple[str, str, float]] = {}
        self.sessions: dict[str, BrowserSession] = {}

    def cookie(self, response: Response, key: str, value: str, lifetime: int) -> None:
        response.set_cookie(
            key, value, max_age=lifetime, path=MOUNT, secure=self.secure,
            httponly=True, samesite="lax",
        )

    def require_origin(self, connection: HTTPConnection) -> None:
        if connection.headers.get("origin") != self.origin:
            raise HTTPException(403, "Источник запроса не совпадает с адресом GPT Researcher.")

    def begin(self) -> RedirectResponse:
        now = time.monotonic()
        self.transactions = {key: value for key, value in self.transactions.items() if value[2] > now}
        if len(self.transactions) >= 2048:
            raise HTTPException(503, "Вход временно недоступен.")
        state = secrets.token_urlsafe(32)
        handle = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        self.transactions[handle] = (state, verifier, now + 300)
        query = urlencode({
            "response_type": "code",
            "client_id": APPLICATION,
            "redirect_uri": self.origin + CALLBACK,
            "scope": "openid email profile",
            "state": state,
            "nonce": secrets.token_urlsafe(32),
            "code_challenge": challenge.decode("ascii").rstrip("="),
            "code_challenge_method": "S256",
        })
        response = RedirectResponse(f"{self.issuer}/oidc/authorize?{query}", status_code=303)
        self.cookie(response, self.state_cookie, handle, 300)
        return response

    async def finish(self, connection: HTTPConnection, state: str, code: str) -> RedirectResponse:
        expected = self.transactions.pop(connection.cookies.get(self.state_cookie, ""), None)
        if (
            not expected or time.monotonic() >= expected[2]
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}", state)
            or not secrets.compare_digest(expected[0], state) or not code
        ):
            raise HTTPException(400, "Ссылка входа устарела. Откройте приложение снова.")

        started = time.monotonic()
        response = await self.auth_call("POST", "/oidc/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": APPLICATION,
            "redirect_uri": self.origin + CALLBACK,
            "code_verifier": expected[1],
        })
        if response.status_code != 200:
            raise HTTPException(401, "Central Auth не подтвердил вход.")
        try:
            data = response.json()
            token = data["access_token"]
            lifetime = data["expires_in"]
            if not isinstance(token, str) or not token or type(lifetime) is not int or lifetime < 1:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise HTTPException(503, "Некорректный ответ Central Auth.") from None
        session = BrowserSession(token, started + lifetime)
        await self.check(session)

        now = time.monotonic()
        self.sessions = {key: value for key, value in self.sessions.items() if value.deadline > now}
        self.sessions.pop(connection.cookies.get(self.session_cookie, ""), None)
        if len(self.sessions) >= 2048:
            raise HTTPException(503, "Вход временно недоступен.")
        session_id = secrets.token_urlsafe(32)
        self.sessions[session_id] = session
        result = RedirectResponse(MOUNT + "/", status_code=303)
        self.cookie(result, self.state_cookie, "", 0)
        self.cookie(result, self.session_cookie, session_id, int(session.deadline - now))
        return result

    async def auth_call(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = await self.http.request(method, self.auth_origin + path, **kwargs)
        except httpx.RequestError:
            raise HTTPException(503, "Central Auth временно недоступен.") from None
        if response.status_code >= 500 or response.status_code == 429:
            raise HTTPException(503, "Central Auth временно недоступен.")
        return response

    async def admit(self, connection: HTTPConnection) -> Admission:
        key = connection.cookies.get(self.session_cookie, "")
        session = self.sessions.get(key)
        if not session or session.deadline <= time.monotonic():
            self.sessions.pop(key, None)
            raise HTTPException(401, "Войдите через Central Auth.")
        try:
            return await self.check(session)
        except HTTPException as error:
            if error.status_code in {401, 403}:
                self.sessions.pop(key, None)
            raise

    async def check(self, session: BrowserSession) -> Admission:
        started = time.monotonic()
        wall_started = time.time()
        response = await self.auth_call("GET", "/auth/me", headers={
            "Authorization": "Bearer " + session.token,
        })
        if response.status_code != 200:
            if response.status_code in {401, 403}:
                raise HTTPException(response.status_code, "Central Auth не подтвердил доступ.")
            raise HTTPException(503, "Не удалось проверить доступ через Central Auth.")
        try:
            profile = response.json()
            proof = profile["application_access"]
            observed = datetime.fromisoformat(proof["observed_at"]).timestamp()
            expires = datetime.fromisoformat(proof["expires_at"]).timestamp()
            subject = profile["id"]
            name = profile["display_name"]
            applications = proof["applications"]
            received = time.time()
            if (
                proof["schema_version"] != 1 or proof["issuer"] != self.issuer
                or proof["subject"] != subject or not isinstance(subject, str) or not subject
                or not isinstance(name, str) or not name.strip()
                or type(proof["revision"]) is not int or proof["revision"] < 1
                or proof["role"] not in {"user", "admin"}
                or type(proof["enforced"]) is not bool
                or not isinstance(applications, list) or len(applications) > 128
                or any(not isinstance(key, str) or not re.fullmatch(r"[a-z0-9-]{1,64}", key)
                       for key in applications)
                or len(set(applications)) != len(applications)
                or not 0 < expires - observed <= 60.001
                or not wall_started - 5 <= observed <= received + 5
                or expires <= received
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            raise HTTPException(503, "Не удалось подтвердить актуальные права PDLC.") from None

        admin = proof["role"] == "admin"
        if proof["enforced"] is not True or (not admin and APPLICATION not in applications):
            raise HTTPException(403, "Нет доступа к GPT Researcher.")
        deadline = min(session.deadline, started + 60, time.monotonic() + expires - received)
        if deadline <= time.monotonic():
            raise HTTPException(401, "Срок входа истёк. Войдите через Central Auth.")
        return Admission(name, subject, frozenset(applications), admin, deadline)

    async def account_presentation(self, connection: HTTPConnection, admission: Admission) -> dict | None:
        session = self.sessions.get(connection.cookies.get(self.session_cookie, ""))
        if not session or session.deadline <= time.monotonic():
            return None
        try:
            response = await self.auth_call("GET", "/auth/v2/account/presentation", headers={
                "Authorization": "Bearer " + session.token,
            })
            if response.status_code != 200:
                return None
            profile = response.json()
            name, avatar = profile["display_name"], profile["avatar_png"]
            if (profile["id"] != admission.subject or not isinstance(name, str) or not name.strip()
                    or (avatar is not None and not isinstance(avatar, str))):
                return None
            return {"id": admission.subject, "name": name, "avatar_png": avatar}
        except (HTTPException, KeyError, TypeError, ValueError):
            return None

    def logout(self, connection: HTTPConnection) -> RedirectResponse:
        self.require_origin(connection)
        self.sessions.pop(connection.cookies.get(self.session_cookie, ""), None)
        query = urlencode({"client_id": APPLICATION})
        response = RedirectResponse(f"{self.issuer}/oidc/logout?{query}", status_code=303)
        self.cookie(response, self.session_cookie, "", 0)
        return response
