"""Match a weekly chart and write it to the "N years ago" playlist."""
import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .charts import Song
from .matching import Match, find_track, queries
from .store import Store, song_key

NAME = "Italy Top Hits: This Week {years_ago} Years Ago"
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
                retry_misses: bool = False,
                make_queries: Callable[[Song], list[str]] = queries) -> Result:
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
            match = find_track(song, search, make_queries)
            store.put_match(key, match)
        if match and match.accepted:
            result.uris.append(match.uri)
            result.matched.append((song, match))
        else:
            result.missing.append((song, match))
    result.uris = list(dict.fromkeys(result.uris))
    return result


def forget_unplayable(songs: list[Song], store: Store,
                      playable: Callable[[list[str]], set[str]]) -> None:
    """Videos get deleted or blocked: drop those matches, so they are searched again."""
    known = {}
    for key in {song_key(song) for song in songs}:
        _, match = store.get_match(key)
        if match and match.accepted:
            known[key] = match.uri
    if known:
        alive = playable(sorted(set(known.values())))
        for key, uri in known.items():
            if uri not in alive:
                store.forget_match(key)


class PlaylistApi(Protocol):
    def own_playlists(self) -> list[dict[str, Any]]: ...
    def playlist_url(self, playlist_id: str) -> str: ...
    def create_playlist(self, name: str, description: str,
                        public: bool) -> dict[str, Any]: ...
    def replace_items(self, playlist_id: str, uris: list[str]) -> bool: ...
    def set_details(self, playlist_id: str, name: str, description: str) -> None: ...


@dataclass
class Published:
    url: str
    changed: bool


class Publisher:
    def __init__(self, api: PlaylistApi, store: Store, public: bool = True) -> None:
        self.api = api
        self.store = store
        self.public = public
        self._existing: dict[str, dict[str, Any]] | None = None

    def existing(self) -> dict[str, dict[str, Any]]:
        """The user's own playlists, fetched once: {id: playlist}."""
        if self._existing is None:
            self._existing = {p["id"]: p for p in self.api.own_playlists()}
        return self._existing

    def publish(self, years_ago: int, date: dt.date, result: Result) -> Published | None:
        """Create or overwrite the playlist. None if it was left alone."""
        if not result.uris or result.found * 2 < result.total:
            return None  # something is wrong: keep last week's songs
        name = NAME.format(years_ago=years_ago)
        description = DESCRIPTION.format(
            date=date, found=result.found, total=result.total)
        existing = self.existing()
        playlist = existing.get(self.store.get_playlist_id(years_ago) or "") or next(
            (p for p in existing.values() if p["name"] == name), None)
        if playlist is None:
            playlist = self.api.create_playlist(name, description, self.public)
            existing[playlist["id"]] = playlist
        # Saved before filling, so a failure here does not cause a duplicate later.
        self.store.put_playlist(years_ago, playlist["id"])
        changed = self.api.replace_items(playlist["id"], result.uris)
        self.api.set_details(playlist["id"], name, description)
        return Published(self.api.playlist_url(playlist["id"]), changed)
