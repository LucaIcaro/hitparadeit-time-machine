"""What the Spotify and YouTube clients share: sign-in storage, retries, errors."""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import net
from .fsutil import write_atomic

MAX_WAIT = 90  # longest rate-limit pause we sit through, in seconds

Json = dict[str, Any]


class ServiceError(Exception):
    pass


class AuthError(ServiceError):
    pass


class RateLimited(ServiceError):
    pass


class QuotaExceeded(ServiceError):
    """Nothing is wrong: the daily allowance is used up."""


class Client:
    name: str
    api: str
    login_command: str

    def __init__(self, client_id: str, client_secret: str, token_path: Path,
                 opener: Callable[[urllib.request.Request], net.Response] = net.fetch,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.token_path = token_path
        self._open = opener
        self._sleep = sleep
        self._token: Json | None = None

    # --- sign-in -------------------------------------------------------
    def _token_request(self, form: dict[str, str]) -> urllib.request.Request:
        raise NotImplementedError

    def _request_token(self, form: dict[str, str]) -> None:
        status, _, body = self._send(self._token_request(form))
        if status == 0:
            raise ServiceError(f"Could not reach {self.name}. Try again later.")
        if status != 200:
            if b"invalid_grant" in body:
                raise AuthError(f"Your {self.name} sign-in has expired. Run: "
                                f"{self.login_command}")
            # The body is left out on purpose: it has no place in a log.
            raise AuthError(f"{self.name} token request failed ({status})")
        self._keep_token(json.loads(body), form["grant_type"] == "refresh_token")

    def _keep_token(self, token: Json, refreshed: bool = False) -> None:
        token["expires_at"] = time.time() + token.get("expires_in", 3600) - 60
        # A refresh does not always return a new refresh token: keep the old one.
        if refreshed and self._token:
            token.setdefault("refresh_token", self._token["refresh_token"])
            token["signed_in_at"] = self._token.get("signed_in_at", 0)
        else:
            token["signed_in_at"] = time.time()
        self._token = token
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.token_path, json.dumps(token).encode())

    def _load(self) -> Json:
        if self._token is None:
            if not self.token_path.exists():
                raise AuthError(f"Not signed in to {self.name}. Run: "
                                f"{self.login_command}")
            self._token = json.loads(self.token_path.read_text())
        return self._token

    def sign_in_age_days(self) -> int:
        return int((time.time() - self._load().get("signed_in_at", 0)) / 86400)

    def _access_token(self, force_refresh: bool = False) -> str:
        token = self._load()
        if force_refresh or time.time() >= token["expires_at"]:
            self._request_token({"grant_type": "refresh_token",
                                 "refresh_token": token["refresh_token"]})
        return str(self._load()["access_token"])

    # --- requests ------------------------------------------------------
    def _send(self, request: urllib.request.Request) -> net.Response:
        """Status 0 stands for "no answer" (network down, timeout)."""
        try:
            return self._open(request)
        except (urllib.error.URLError, TimeoutError):
            return 0, {}, b""

    def _check_quota(self, path: str, status: int, body: bytes) -> None:
        """Raise QuotaExceeded if the answer means that waiting will not help today."""

    def _transient(self, path: str, status: int, body: bytes) -> bool:
        """A passing failure after which even a POST is safe to repeat."""
        return False

    def call(self, method: str, path: str, params: Json | None = None,
             body: Json | None = None) -> Json:
        url = self.api + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = None if body is None else json.dumps(body).encode()
        refreshed, attempts = False, 0
        while True:
            request = urllib.request.Request(url, data=data, method=method, headers={
                "Authorization": "Bearer " + self._access_token(),
                "Content-Type": "application/json"})
            status, headers, raw = self._send(request)
            if 200 <= status < 300:
                result: Json = json.loads(raw) if raw.strip() else {}
                return result
            self._check_quota(path, status, raw)
            attempts += 1
            if status == 401 and not refreshed:
                self._access_token(force_refresh=True)
                refreshed = True
            elif status == 429 and attempts <= 5:
                wait = int(headers.get("retry-after") or 5)
                if wait > MAX_WAIT:
                    raise RateLimited(
                        f"{self.name} asks to wait {wait // 60} minutes. Progress is "
                        "saved: run the same command again later.")
                self._sleep(wait + 1)
            # A POST that failed half-way may have worked: never repeat it, unless
            # the service is known to have dropped it.
            elif attempts <= 3 and (self._transient(path, status, raw) or (
                    method != "POST" and (status == 0 or status >= 500))):
                self._sleep(2 ** attempts)
            else:
                # The reply goes to the log only: errors are also sent as notifications.
                print(f"{self.name} answered: {raw[:300]!r}", file=sys.stderr)
                raise ServiceError(f"{self.name}: {method} {path} failed ({status})")
