"""Minimal Spotify Web API client (authorization code flow)."""
import base64
import secrets
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from . import net
from .service import AuthError, Client, Json

ACCOUNTS = "https://accounts.spotify.com"
SCOPE = "playlist-read-private playlist-modify-public playlist-modify-private"
DEFAULT_REDIRECT = "http://127.0.0.1:8888/callback"
WARN_AFTER_DAYS = 150  # Spotify ends a sign-in after six months


class Spotify(Client):
    name = "Spotify"
    api = "https://api.spotify.com/v1"
    login_command = "python3 -m timemachine login"

    def __init__(self, client_id: str, client_secret: str, token_path: Path,
                 redirect_uri: str = DEFAULT_REDIRECT,
                 opener: Callable[[urllib.request.Request], net.Response] = net.fetch,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        super().__init__(client_id, client_secret, token_path, opener, sleep)
        self.redirect_uri = redirect_uri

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

    def _token_request(self, form: dict[str, str]) -> urllib.request.Request:
        basic = base64.b64encode(
            f"{self.client_id}:{self.client_secret}".encode()).decode()
        return urllib.request.Request(
            ACCOUNTS + "/api/token", data=urllib.parse.urlencode(form).encode(),
            headers={"Authorization": "Basic " + basic,
                     "Content-Type": "application/x-www-form-urlencoded"})

    # --- requests ------------------------------------------------------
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

    def own_playlists(self) -> list[Json]:
        user = self.me()["id"]
        return [p for p in self.my_playlists() if p["owner"]["id"] == user]

    @staticmethod
    def playlist_url(playlist_id: str) -> str:
        return f"https://open.spotify.com/playlist/{playlist_id}"

    def create_playlist(self, name: str, description: str, public: bool) -> Json:
        return self.call("POST", "/me/playlists", body={
            "name": name, "description": description, "public": public})

    def set_details(self, playlist_id: str, name: str, description: str) -> None:
        self.call("PUT", f"/playlists/{playlist_id}",
                  body={"name": name, "description": description})

    def replace_items(self, playlist_id: str, uris: list[str]) -> bool:
        """Returns whether anything was written: here, always."""
        self.call("PUT", f"/playlists/{playlist_id}/items", body={"uris": uris[:100]})
        for start in range(100, len(uris), 100):
            self.call("POST", f"/playlists/{playlist_id}/items",
                      body={"uris": uris[start:start + 100]})
        return True
