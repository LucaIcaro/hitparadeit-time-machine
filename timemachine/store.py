"""Remember matches and playlists between runs, and read manual overrides."""
import csv
import re
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from .charts import Song
from .matching import Match, normalize

RETRY_MISSES_AFTER = 30 * 86400  # the catalogue grows: look again after a month


def make_key(artist: str, title: str) -> str:
    return f"{normalize(artist)}|{normalize(title)}"


def song_key(song: Song) -> str:
    return make_key(song.artist, song.title)


def to_uri(value: str) -> str:
    """Accept a track URI, an open.spotify.com link, or 'skip'."""
    value = value.strip()
    if value.lower() == "skip":
        return "skip"
    found = re.search(r"(?:spotify:track:|/track/)([A-Za-z0-9]{22})", value)
    if not found:
        raise ValueError(f"not a Spotify track link: {value!r}")
    return "spotify:track:" + found.group(1)


def load_overrides(path: Path,
                   parse: Callable[[str], str] = to_uri) -> dict[str, str]:
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return {make_key(row["artist"], row["title"]): parse(row["uri"])
                for row in csv.DictReader(handle) if (row.get("uri") or "").strip()}


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS matches (
                key TEXT PRIMARY KEY, uri TEXT, name TEXT, artist TEXT,
                score REAL, accepted INTEGER, checked REAL);
            CREATE TABLE IF NOT EXISTS playlists (
                years_ago INTEGER PRIMARY KEY, id TEXT);
        """)

    def get_match(self, key: str) -> tuple[bool, Match | None]:
        """(still valid?, Match or None)"""
        row = self.db.execute("SELECT uri, name, artist, score, accepted, checked "
                              "FROM matches WHERE key = ?", (key,)).fetchone()
        if row is None or (not row[4] and time.time() - row[5] > RETRY_MISSES_AFTER):
            return False, None
        if row[0] is None:
            return True, None
        uri, name, artist, score, accepted, _ = row
        return True, Match(uri, name, artist, score, bool(accepted))

    def put_match(self, key: str, match: Match | None) -> None:
        values = ((match.uri, match.name, match.artist, match.score, match.accepted)
                  if match else (None, None, None, 0, False))
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO matches VALUES (?,?,?,?,?,?,?)",
                            (key, *values, time.time()))

    def forget_match(self, key: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM matches WHERE key = ?", (key,))

    def get_playlist_id(self, years_ago: int) -> str | None:
        row = self.db.execute("SELECT id FROM playlists WHERE years_ago = ?",
                              (years_ago,)).fetchone()
        return row[0] if row else None

    def put_playlist(self, years_ago: int, playlist_id: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO playlists VALUES (?,?)",
                            (years_ago, playlist_id))

    def close(self) -> None:
        self.db.close()
