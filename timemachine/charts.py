"""Find, download (once) and parse HitParadeItalia's weekly singles charts."""
import datetime as dt
import html
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TypeVar

from . import net

SITE = "https://hitparadeitalia.it/"
HOSTS = ("hitparadeitalia.it", "www.hitparadeitalia.it")
FIRST_YEAR = 1959  # the first year with weekly charts
FETCH_DELAY = 20.0  # seconds between downloads: the site blocks bursts


T = TypeVar("T")


class ChartError(Exception):
    pass


class BlockedError(ChartError):
    pass


@dataclass(frozen=True)
class Song:
    rank: int
    title: str
    artist: str
    originals: tuple[str, ...] = ()  # alternative titles given in parentheses
    youtube_id: str = ""


@dataclass(frozen=True)
class Chart:
    date: dt.date
    songs: list[Song]


def years_before(day: dt.date, years: int) -> dt.date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


def index_path(year: int) -> str:
    # The site has two generations of pages.
    if 1983 <= year <= 2017:
        return f"hp_weeks/hpw_{year}.htm"
    return f"hp_weeks/{year}/index.html"


def parse_index(year: int, page: str) -> dict[dt.date, str]:
    """{chart date: page path} for one year."""
    weeks = {}
    for folder, name, digits in re.findall(
            r"href=['\"]?(\d\d/)?(hps?(\d{6}|\d{8})\.html?)", page, re.I):
        text = digits if len(digits) == 8 else f"{str(year)[:2]}{digits}"
        try:
            date = dt.datetime.strptime(text, "%Y%m%d").date()
        except ValueError:
            continue
        if date.year == year:
            prefix = folder or f"{year}/"
            weeks[date] = f"hp_weeks/{prefix}{name}"
    if not weeks:
        raise ChartError(f"{year}: no weekly charts found in the index")
    return weeks


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", fragment)).split())


def _strip_parentheses(value: str) -> tuple[str, list[str]]:
    """Return (value without parentheses, contents of the parentheses)."""
    inside: list[str] = []
    while True:  # innermost first, so nested pairs are removed too
        found = re.findall(r"\(([^()]*)\)", value)
        if not found:
            return " ".join(value.split()), [p.strip() for p in inside if p.strip()]
        inside += found
        value = re.sub(r"\([^()]*\)", " ", value)


def _song(rank: int, title: str, artist: str, fragment: str = "") -> Song:
    title, originals = _strip_parentheses(title)
    video = re.search(r"(?:youtube\.com/watch\?v=|youtu\.be/)([\w-]{11})", fragment)
    return Song(rank, title, _strip_parentheses(artist)[0], tuple(originals),
                video.group(1) if video else "")


def _parse_cards(page: str) -> list[Song]:
    """One card per song (1959-1982 and 2018 onwards)."""
    songs: list[Song] = []
    for card in re.split(r"<div class=['\"]?chart-row['\"]?>", page)[1:]:
        title = re.search(r"brano-dettagli-titolo['\"]?>(.*?)</span>", card, re.S)
        artist = re.search(r"brano-dettagli-artista['\"]?>(.*?)</span>", card, re.S)
        if not title or not artist:
            raise ChartError(f"unreadable entry {len(songs) + 1}")
        songs.append(_song(len(songs) + 1, _text(title.group(1)),
                           _text(artist.group(1)), card))
    return songs


def _parse_table(page: str) -> list[Song]:
    """One table row per song: position, previous, title, artist (1983-2017)."""
    songs: list[Song] = []
    for row in re.split(r"<tr\b[^>]*>", page):
        cells = re.split(r"<td\b[^>]*>", row.split("</tr>")[0])[1:]
        if len(cells) != 4 or not _text(cells[0]).isdigit():
            continue
        rank, title, artist = int(_text(cells[0])), _text(cells[2]), _text(cells[3])
        if rank != len(songs) + 1 or not title or not artist:
            raise ChartError(f"unreadable entry {len(songs) + 1}")
        songs.append(_song(rank, title, artist))
    return songs


def parse_chart(page: str) -> list[Song]:
    parser = _parse_cards if "brano-dettagli-titolo" in page else _parse_table
    songs = parser(page)
    if len(songs) < 10:
        raise ChartError(f"only {len(songs)} songs found, the page layout may "
                         "have changed")
    return songs


def decode(content: bytes) -> str:
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:  # some older pages are Windows-1252
        return content.decode("cp1252", errors="replace")


def _download(path: str) -> tuple[int, bytes]:
    request = urllib.request.Request(SITE + path,
                                     headers={"User-Agent": "chart-reader/1.0"})
    status, _, body = net.fetch(request, redirect_hosts=HOSTS)
    return status, body


class Charts:
    def __init__(self, cache_dir: Path, delay: float = FETCH_DELAY,
                 download: Callable[[str], tuple[int, bytes]] = _download) -> None:
        self.cache = Path(cache_dir)
        self.delay = delay
        self._fetch = download
        self._blocked = False

    def _page(self, path: str, parse: Callable[[str], T]) -> T:
        """Cached page, parsed. A download is only kept if it parses."""
        target = self.cache / path
        if target.exists():
            return parse(decode(target.read_bytes()))
        content = self._download(path)
        result = parse(decode(content))
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_bytes(content)
        os.replace(temporary, target)
        return result

    def _download(self, path: str) -> bytes:
        if self._blocked:
            raise BlockedError(f"{path}: not downloaded, the site is refusing requests")
        # The time of the last request is kept on disk, so that running the
        # command several times in a row does not burst either.
        stamp = self.cache / "last_request"
        if stamp.exists():
            wait = stamp.stat().st_mtime + self.delay - time.time()
            time.sleep(min(max(wait, 0), self.delay))
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.touch()
        try:
            status, content = self._fetch(path)
        except (urllib.error.URLError, TimeoutError) as error:
            raise ChartError(f"{path}: {error}") from error
        finally:
            stamp.touch()
        if status in (403, 429) or b"Accesso negato" in content:
            self._blocked = True
            raise BlockedError(f"{path}: the site refused the download "
                               f"(HTTP {status}), try again later")
        if status != 200:
            raise ChartError(f"{path}: HTTP {status}")
        return content

    def chart_for(self, target: dt.date) -> Chart:
        """The chart dated closest to the target day."""
        if target.year < FIRST_YEAR:
            raise ChartError(f"no weekly charts before {FIRST_YEAR}")
        years = {target.year}
        # Near New Year the closest chart may belong to the neighbouring year.
        for shift in (-7, 7):
            years.add((target + dt.timedelta(days=shift)).year)
        weeks: dict[dt.date, str] = {}
        for year in sorted(years):
            if year >= FIRST_YEAR:
                weeks.update(self._page(index_path(year), partial(parse_index, year)))
        date = min(weeks, key=lambda day: (abs((day - target).days), day))
        if abs((date - target).days) > 14:
            raise ChartError(f"no chart within two weeks of {target}")
        return Chart(date, self._page(weeks[date], parse_chart))
