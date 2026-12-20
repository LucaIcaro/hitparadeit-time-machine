"""HTTP with limits: no surprise redirects, no unbounded responses."""
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Collection
from typing import IO, Any

MAX_BYTES = 5_000_000
TIMEOUT = 30  # seconds
Response = tuple[int, dict[str, str], bytes]  # status, lower-case headers, body


class _Redirects(urllib.request.HTTPRedirectHandler):
    """urllib resends headers, including credentials, to wherever it is redirected."""

    def __init__(self, hosts: Collection[str]) -> None:
        self.hosts = hosts

    def redirect_request(self, req: urllib.request.Request, fp: IO[bytes], code: int,
                         msg: str, headers: Any,
                         newurl: str) -> urllib.request.Request | None:
        target = urllib.parse.urlsplit(newurl)
        if target.scheme != "https" or target.hostname not in self.hosts:
            return None  # reported to the caller as a 3xx status
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(request: urllib.request.Request,
          redirect_hosts: Collection[str] = ()) -> Response:
    """Return any HTTP status without raising; URLError if there is no response."""
    opener = urllib.request.build_opener(_Redirects(redirect_hosts))
    try:
        response = opener.open(request, timeout=TIMEOUT)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        body: bytes = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise urllib.error.URLError("response too large")
        headers = {key.lower(): value for key, value in response.headers.items()}
        return response.status or 0, headers, body
