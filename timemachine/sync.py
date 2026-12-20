"""Match a weekly chart and write it to the "N years ago" playlist."""
import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .charts import Song
from .matching import Match, find_track
from .spotify import Spotify
from .store import Store, song_key

NAME = "Italian top music {years_ago} years ago"
DESCRIPTION = ("La classifica italiana del {date:%d/%m/%Y}, da hitparadeitalia.it - "
               "{found} canzoni su {total}")


@dataclass
class Result:
    total: int
    uris: list[str] = field(default_factory=list)
    matched: list[tuple[Song, Match]] = field(default_factory=list)
    # With the closest track that was rejected, if any.
    missing: list[tuple[Song, Match | None]] = field(default_factory=list)

    @property
    def found(self) -> int:
        return self.total - len(self.missing)


def match_songs(songs: list[Song], search: Callable[[str], list[dict[str, Any]]],
                store: Store, overrides: dict[str, str],
                retry_misses: bool = False) -> Result:
    result = Result(len(songs))
    for song in songs:
        key = song_key(song)
        if key in overrides:
            if overrides[key] == "skip":
                result.missing.append((song, None))
            else:
                result.uris.append(overrides[key])
            continue
        cached, match = store.get_match(key)
        if not cached or (retry_misses and not (match and match.accepted)):
            match = find_track(song, search)
            store.put_match(key, match)
        if match and match.accepted:
            result.uris.append(match.uri)
            result.matched.append((song, match))
        else:
            result.missing.append((song, match))
    result.uris = list(dict.fromkeys(result.uris))
    return result


class Publisher:
    def __init__(self, spotify: Spotify, store: Store, public: bool = True) -> None:
        self.spotify = spotify
        self.store = store
        self.public = public
        self._existing: dict[str, dict[str, Any]] | None = None

    def existing(self) -> dict[str, dict[str, Any]]:
        """The user's own playlists, fetched once: {id: playlist}."""
        if self._existing is None:
            user = self.spotify.me()["id"]
            self._existing = {p["id"]: p for p in self.spotify.my_playlists()
                              if p["owner"]["id"] == user}
        return self._existing

    def publish(self, years_ago: int, date: dt.date, result: Result) -> str | None:
        """Create or overwrite the playlist. Returns its URL, or None."""
        if not result.uris or result.found * 2 < result.total:
            return None  # something is wrong: keep last week's songs
        name = NAME.format(years_ago=years_ago)
        description = DESCRIPTION.format(
            date=date, found=result.found, total=result.total)
        existing = self.existing()
        playlist = existing.get(self.store.get_playlist_id(years_ago) or "") or next(
            (p for p in existing.values() if p["name"] == name), None)
        if playlist is None:
            playlist = self.spotify.create_playlist(name, description, self.public)
            existing[playlist["id"]] = playlist
        # Saved before filling, so a failure here does not cause a duplicate later.
        self.store.put_playlist(years_ago, playlist["id"])
        self.spotify.replace_items(playlist["id"], result.uris)
        self.spotify.set_description(playlist["id"], description)
        return str(playlist["external_urls"]["spotify"])
