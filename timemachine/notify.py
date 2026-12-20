"""Push notifications through ntfy. They carry a status, never account details."""
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from . import net


class Notifier:
    def __init__(self, url: str | None,
                 send: Callable[[urllib.request.Request], net.Response] = net.fetch
                 ) -> None:
        if url and urllib.parse.urlsplit(url).scheme != "https":
            raise ValueError("NTFY_URL must start with https://")
        self.url = url
        self._send = send

    def __call__(self, message: str, urgent: bool = False) -> None:
        """A failed notification is reported but never fails the run."""
        if not self.url:
            return
        request = urllib.request.Request(self.url, data=message.encode(), headers={
            "Title": "Hitparade time machine",
            "Priority": "high" if urgent else "low"})
        try:
            status, _, _ = self._send(request)
        except (urllib.error.URLError, OSError):
            status = 0
        if not 200 <= status < 300:
            print(f"Notification not sent (status {status})", file=sys.stderr)
