"""Minimal Spotify Web API client (authorization code flow)."""
import base64
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from . import net
from .fsutil import write_atomic

API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
SCOPE = "playlist-read-private playlist-modify-public playlist-modify-private"
DEFAULT_REDIRECT = "http://127.0.0.1:8888/callback"
MAX_WAIT = 90  # longest rate-limit pause we sit through, in seconds
WARN_AFTER_DAYS = 150  # Spotify ends a sign-in after six months

Json = dict[str, Any]


class SpotifyError(Exception):
    pass


class AuthError(SpotifyError):
    pass


class RateLimited(SpotifyError):
    pass


class Spotify:
    def __init__(self, client_id: str, client_secret: str, token_path: Path,
                 redirect_uri: str = DEFAULT_REDIRECT,
                 opener: Callable[[urllib.request.Request], net.Response] = net.fetch,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.token_path = token_path
        self.redirect_uri = redirect_uri
        self._open = opener
        self._sleep = sleep
        self._token: Json | None = None

    # --- sign-in -------------------------------------------------------
    def authorize_url(self, state: str) -> str:
        return ACCOUNTS + "/authorize?" + urllib.parse.urlencode({
            "client_id": self.client_id, "response_type": "code",
            "redirect_uri": self.redirect_uri, "scope": SCOPE, "state": state})

    def login(self, manual: bool = False, output: Callable[[str], None] = print,
              prompt: Callable[[str], str] = input) -> None:
        state = secrets.token_urlsafe(16)
        output("Open this address in a browser and approve access:\n\n"
               f"  {self.authorize_url(state)}\n")
        if manual:
            output("The browser will then fail to load a 127.0.0.1 page. That is "
                   "expected.")
            url = prompt("Paste the full address of that page here: ").strip()
        else:
            url = self._wait_for_callback(output)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if query.get("state", [""])[0] != state or "code" not in query:
            raise AuthError("Sign-in failed: "
                            + query.get("error", ["unexpected redirect address"])[0])
        self._request_token({"grant_type": "authorization_code",
                             "code": query["code"][0],
                             "redirect_uri": self.redirect_uri})

    def _wait_for_callback(self, output: Callable[[str], None]) -> str:
        target = urllib.parse.urlparse(self.redirect_uri)
        received: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if urllib.parse.urlparse(self.path).path != target.path:
                    self.send_error(404)
                    return
                received.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"Done. You can close this tab.")

            def log_message(self, *args: Any) -> None:  # keep the code out of the logs
                pass

        with HTTPServer((target.hostname or "", target.port or 80), Handler) as server:
            output("Waiting for the browser (Ctrl+C to cancel)...")
            while not received:
                server.handle_request()
        return received[0]

    def _request_token(self, form: dict[str, str]) -> None:
        basic = base64.b64encode(
            f"{self.client_id}:{self.client_secret}".encode()).decode()
        request = urllib.request.Request(
            ACCOUNTS + "/api/token", data=urllib.parse.urlencode(form).encode(),
            headers={"Authorization": "Basic " + basic,
                     "Content-Type": "application/x-www-form-urlencoded"})
        status, _, body = self._send(request)
        if status == 0:
            raise SpotifyError("Could not reach Spotify. Try again later.")
        if status != 200:
            if b"invalid_grant" in body:
                raise AuthError("Your Spotify sign-in has expired. Run: "
                                "python3 -m timemachine login")
            # The body is left out on purpose: it has no place in a log.
            raise AuthError(f"Token request failed ({status})")
        token: Json = json.loads(body)
        token["expires_at"] = time.time() + token.get("expires_in", 3600) - 60
        # Spotify does not always send a new refresh token: keep the old one.
        if form["grant_type"] == "refresh_token" and self._token:
            token.setdefault("refresh_token", self._token["refresh_token"])
            token["signed_in_at"] = self._token.get("signed_in_at", 0)
        else:
            token["signed_in_at"] = time.time()
        self._save(token)

    def _save(self, token: Json) -> None:
        self._token = token
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.token_path, json.dumps(token).encode())

    def _send(self, request: urllib.request.Request) -> net.Response:
        """Status 0 stands for "no answer" (network down, timeout)."""
        try:
            return self._open(request)
        except (urllib.error.URLError, TimeoutError):
            return 0, {}, b""

    def _load(self) -> Json:
        if self._token is None:
            if not self.token_path.exists():
                raise AuthError("Not signed in. Run: python3 -m timemachine login")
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
    def call(self, method: str, path: str, params: Json | None = None,
             body: Json | None = None) -> Json:
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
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
            attempts += 1
            if status == 401 and not refreshed:
                self._access_token(force_refresh=True)
                refreshed = True
            elif status == 429 and attempts <= 5:
                wait = int(headers.get("retry-after") or 5)
                if wait > MAX_WAIT:
                    raise RateLimited(
                        f"Spotify asks to wait {wait // 60} minutes. Progress is "
                        "saved: run the same command again later.")
                self._sleep(wait + 1)
            # A POST that failed half-way may have worked: never repeat it.
            elif (status == 0 or status >= 500) and method != "POST" and attempts <= 3:
                self._sleep(2 ** attempts)
            else:
                raise SpotifyError(f"{method} {path} failed ({status}): {raw[:300]!r}")

    def me(self) -> Json:
        return self.call("GET", "/me")

    def search_tracks(self, query: str) -> list[Json]:
        # Development-mode apps get at most 10 results.
        result = self.call("GET", "/search",
                           {"q": query, "type": "track", "limit": 10})
        return [item for item in result["tracks"]["items"] if item]

    def my_playlists(self) -> Iterator[Json]:
        offset = 0
        while True:
            page = self.call("GET", "/me/playlists", {"limit": 50, "offset": offset})
            yield from (item for item in page["items"] if item)
            if not page.get("next"):
                return
            offset += 50

    def create_playlist(self, name: str, description: str, public: bool) -> Json:
        return self.call("POST", "/me/playlists", body={
            "name": name, "description": description, "public": public})

    def set_description(self, playlist_id: str, description: str) -> None:
        self.call("PUT", f"/playlists/{playlist_id}",
                  body={"description": description})

    def replace_items(self, playlist_id: str, uris: list[str]) -> None:
        self.call("PUT", f"/playlists/{playlist_id}/items", body={"uris": uris[:100]})
        for start in range(100, len(uris), 100):
            self.call("POST", f"/playlists/{playlist_id}/items",
                      body={"uris": uris[start:start + 100]})
