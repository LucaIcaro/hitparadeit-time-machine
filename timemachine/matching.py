"""Find the track or video for a chart song, and refuse doubtful results."""
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import combinations
from typing import Any

from .charts import Song

MIN_TITLE, MIN_ARTIST = 0.85, 0.8
GOOD_ENOUGH = 0.95

_ARTICLES = {"the", "a", "an", "il", "lo", "la", "i", "gli", "le", "un", "uno", "una"}
_SPLIT_ARTISTS = re.compile(
    r"\s*(?:&|,|/|\+|\s(?:e|and|feat\.?|ft\.?|featuring|con|with|x|vs\.?)\s)\s*", re.I)
_IMITATIONS = re.compile(r"\b(karaoke|tribute|made famous|in the style of|cover|parodia|"
    r"tutorial|nightcore|sped up|slowed|base musicale|8d audio)\b", re.I)
_VARIANTS = re.compile(
    r"\b(live|remix|instrumental|strumentale|dal vivo|acoustic|acustic[ao]|extended|"
    r"concerto|legendado|traducao|tradução|(?:19|20)\d\d version)\b", re.I)
_SUFFIX = re.compile(
    r"\s+-\s+.*\b(remaster\w*|version|versione|mix|edit|mono|stereo|live|from|dal film|"
    r"feat|radio|original|bonus|\d{4})\b.*$", re.I)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.lower())
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = re.sub(r"['’`´]", "", value).replace("&", " e ")
    words = re.sub(r"[^a-z0-9]+", " ", value).split()
    if len(words) > 1 and words[0] in _ARTICLES:
        words = words[1:]
    return " ".join(words)


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _base_title(name: str) -> str:
    name = _SUFFIX.sub("", name)
    return re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", name)


def title_variants(song: Song) -> list[str]:
    """The chart title, its parts for double A-sides, then original titles."""
    parts = re.split(r"[/|]", song.title) if re.search(r"[/|]", song.title) else []
    variants = [song.title, *parts, *song.originals]
    return list(dict.fromkeys(v.strip() for v in variants if v.strip()))


def artist_variants(artist: str) -> list[str]:
    parts = _SPLIT_ARTISTS.split(artist)
    return list(dict.fromkeys(v.strip() for v in [artist, *parts] if v.strip()))


def _artist_similarity(wanted: str, found: str) -> float:
    a, b = normalize(wanted), normalize(found)
    score = _ratio(a, b)
    words = a.split()
    joined = b.replace(" ", "")
    # Duos listed under one made-up name: "Mina / Adriano Celentano" -> "MINACELENTANO"
    if len(words) > 1 and any("".join(pick) == joined for size in range(2, len(words) + 1)
                              for pick in combinations(words, size)):
        score = max(score, 0.9)
    short, long = sorted((words, b.split()), key=len)
    # "Celentano" / "Adriano Celentano", "Marino Marini" / "Marino Marini Quartet"
    if short and (len(short) > 1 and set(short) <= set(long)
                  or len(short) == 1 and len(short[0]) >= 5 and short[0] == long[-1]):
        score = max(score, 0.9)
    return score


@dataclass
class Match:
    uri: str
    name: str
    artist: str
    score: float
    accepted: bool


def score_track(song: Song, track: dict[str, Any]) -> Match:
    names = [a["name"] for a in track.get("artists", [])]
    album = track.get("album", {}).get("name", "")
    source = f"{song.title} {song.artist}"
    everything = f"{track['name']} {album} {' '.join(names)}"
    title = max(
        (_ratio(normalize(wanted), normalize(found))
         for wanted in title_variants(song)
         for found in (track["name"], _base_title(track["name"]))), default=0.0)
    artist = max((_artist_similarity(wanted, found)
                  for wanted in artist_variants(song.artist) for found in names),
                 default=0.0)
    penalty = float(track.get("penalty", 0.0))
    if _VARIANTS.search(track["name"]) and not _VARIANTS.search(source):
        penalty += 0.1
    imitation = bool(_IMITATIONS.search(everything)
                     and not _IMITATIONS.search(source))
    accepted = title >= MIN_TITLE and artist >= MIN_ARTIST and not imitation
    score = 0.0 if imitation else (title + artist) / 2 - penalty
    return Match(track["uri"], track["name"], ", ".join(names), round(score, 3), accepted)


def _clean(value: str) -> str:
    return value.replace('"', " ")


def queries(song: Song) -> list[str]:
    """Search strings, strictest first."""
    artists = artist_variants(song.artist)
    main = artists[1] if len(artists) > 1 else artists[0]
    titles = title_variants(song)
    result = [f'track:"{_clean(titles[0])}" artist:"{_clean(main)}"']
    result += [f"{_clean(t)} {_clean(main)}" for t in titles[:3]]
    if main != song.artist:
        result.append(f"{_clean(titles[0])} {_clean(song.artist)}")
    result.append(_clean(titles[0]))  # title only: the artist is still checked
    return list(dict.fromkeys(result))


def few_queries(song: Song) -> list[str]:
    """At most two plain searches, for a service that allows only 100 a day."""
    artists = artist_variants(song.artist)
    main = artists[1] if len(artists) > 1 else artists[0]
    parts = [p for p in re.split(r"[/|]", song.title) if p.strip()] or [song.title]
    texts = [f"{title} {main}" for title in [*parts, *song.originals]]
    texts.append(f"{parts[0]} {song.artist}")
    # YouTube reads quotes, "-" and "|" as search operators.
    plain = [" ".join(re.sub(r'["|/-]', " ", text).split()) for text in texts]
    return list(dict.fromkeys(plain))[:2]


def find_track(song: Song, search: Callable[[str], list[dict[str, Any]]],
               make_queries: Callable[[Song], list[str]] = queries) -> Match | None:
    """Return the best Match, which may be rejected, or None if nothing at all."""
    best: Match | None = None
    for query in make_queries(song):
        for track in search(query):
            candidate = score_track(song, track)
            if best is None or (candidate.accepted, candidate.score) > (best.accepted,
                                                                        best.score):
                best = candidate
        if best and best.accepted and best.score >= GOOD_ENOUGH:
            break
    return best
