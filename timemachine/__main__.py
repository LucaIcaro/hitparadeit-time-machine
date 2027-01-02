import argparse
import csv
import datetime as dt
import fcntl
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import charts, matching, spotify, store, sync, youtube
from .notify import Notifier
from .service import AuthError, QuotaExceeded, RateLimited, ServiceError

ROOT = Path(__file__).resolve().parent.parent
DECADES = [10, 20, 30, 40, 50, 60, 70]


class AlreadyRunning(Exception):
    pass


@contextmanager
def single_run(data: Path) -> Iterator[None]:
    """Two overlapping runs would double the load on the site."""
    data.mkdir(parents=True, exist_ok=True)
    with (data / "lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning("Another run is in progress.") from None
        yield


def load_env(path: Path) -> None:
    if path.exists():
        for line in path.read_text().splitlines():
            key, separator, value = line.strip().partition("=")
            if separator and not key.startswith("#"):
                os.environ.setdefault(key.removeprefix("export ").strip(),
                                      value.strip().strip("\"'"))


def parse_years_ago(text: str) -> list[int]:
    values = sorted({int(part) for part in text.split(",")})
    if not values or values[0] < 1:
        raise argparse.ArgumentTypeError("use positive numbers, such as 10,50")
    return values


def client(args: argparse.Namespace) -> spotify.Spotify | youtube.YouTube:
    prefix = args.service.upper()
    client_id = os.environ.get(f"{prefix}_CLIENT_ID")
    secret = os.environ.get(f"{prefix}_CLIENT_SECRET")
    if not client_id or not secret:
        raise AuthError(f"Set {prefix}_CLIENT_ID and {prefix}_CLIENT_SECRET "
                        "(see README).")
    if args.service == "youtube":
        return youtube.YouTube(client_id, secret, args.data / "youtube-token.json")
    return spotify.Spotify(client_id, secret, args.data / "token.json",
                           os.environ.get("SPOTIFY_REDIRECT_URI",
                                          spotify.DEFAULT_REDIRECT))


def latest_saturday(today: dt.date) -> dt.date:
    """Charts are dated on Saturdays. A daily job must not move on in midweek."""
    return today - dt.timedelta(days=(today.weekday() - 5) % 7)


def _harmless(cell: Any) -> Any:
    """Titles come from strangers: a spreadsheet must not run one as a formula."""
    if isinstance(cell, str) and cell.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + cell
    return cell


def write_missing(path: Path, rows: list[list[Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["years_ago", "chart_date", "rank", "artist", "title",
                         "closest_artist", "closest_title", "closest_uri"])
        writer.writerows([_harmless(cell) for cell in row] for row in rows)


def show_charts(args: argparse.Namespace, source: charts.Charts) -> int:
    failed = 0
    for years_ago in args.years_ago:
        try:
            chart = source.chart_for(charts.years_before(args.date, years_ago))
        except charts.ChartError as error:
            print(f"{years_ago} years ago: {error}", file=sys.stderr)
            failed += 1
            continue
        print(f"{years_ago} years ago ({chart.date:%d/%m/%Y})")
        for song in chart.songs[:args.limit]:
            print(f"  {song.rank:3}. {song.artist} - {song.title}")
    return 1 if failed else 0


def new_songs(source: charts.Charts, args: argparse.Namespace, years_ago: int,
              songs: list[charts.Song]) -> int | None:
    """How many were not in the chart used a week earlier. None if that one is unknown."""
    week_before = args.date - dt.timedelta(days=7)
    try:
        previous = source.chart_for(charts.years_before(week_before, years_ago))
    except charts.ChartError as error:  # only a detail of the message: carry on
        print(f"{years_ago} years ago: no comparison with last week ({error})",
              file=sys.stderr)
        return None
    before = {store.song_key(song) for song in previous.songs[:args.limit]}
    return len({store.song_key(song) for song in songs} - before)


def update(args: argparse.Namespace, source: charts.Charts, notify: Notifier) -> int:
    """Match every decade and, for `sync`, write the playlists."""
    api = client(args)
    age = api.sign_in_age_days()
    on_youtube = args.service == "youtube"
    suffix = "-youtube" if on_youtube else ""
    overrides = store.load_overrides(args.data / f"overrides{suffix}.csv",
                                     youtube.video_id if on_youtube else store.to_uri)
    memory = store.Store(args.data / ("youtube.db" if on_youtube else "state.db"))
    make_queries = matching.few_queries if on_youtube else matching.queries
    publisher = sync.Publisher(api, memory, public=not args.private)
    missing: list[list[Any]] = []
    problems: list[str] = []
    paused: list[str] = []
    summary: list[str] = []
    total_new = 0

    def problem(years_ago: int, reason: object) -> None:
        problems.append(f"{years_ago} years ago: {reason}")
        print(problems[-1], file=sys.stderr)

    try:
        for years_ago in args.years_ago:
            try:
                chart = source.chart_for(charts.years_before(args.date, years_ago))
                songs = chart.songs[:args.limit]
                if isinstance(api, youtube.YouTube):
                    sync.forget_unplayable(songs, memory, api.playable)
                result = sync.match_songs(songs, api.search_tracks, memory, overrides,
                                          args.retry_misses, make_queries)
                line = (f"{years_ago} years ago ({chart.date:%d/%m/%Y}): "
                        f"{result.found}/{result.total} found")
                changed = False
                if args.command == "sync":
                    published = publisher.publish(years_ago, chart.date, result)
                    if published is None:
                        problem(years_ago, f"only {result.found} of {result.total} songs "
                                           "found, playlist left unchanged")
                    else:
                        changed = published.changed
                        line += f"  {published.url}" + ("" if changed else "  (no change)")
            except (AuthError, RateLimited):
                raise  # the other decades would fail the same way
            except QuotaExceeded as pause:
                # Searches and changes are counted apart: another decade may still work.
                paused.append(f"{years_ago} years ago")
                print(f"{years_ago} years ago: {pause}, continues tomorrow", flush=True)
                continue
            except (charts.ChartError, ServiceError) as error:
                problem(years_ago, error)
                continue
            if changed:
                entry = (f"{years_ago} years ago ({chart.date:%d/%m/%Y}): "
                         f"{result.found}/{result.total} songs")
                count = new_songs(source, args, years_ago, songs)
                if count is not None:
                    entry += f", {count} new"
                    total_new += count
                summary.append(entry)
            print(line, flush=True)
            if args.verbose:
                for song, match in result.matched:
                    print(f"  {match.score:.2f} {song.artist} - {song.title}"
                          f"  ->  {match.artist} - {match.name}  [{match.uri}]")
            for song, closest in result.missing:
                near = [closest.artist, closest.name, closest.uri] if closest else [""] * 3
                missing.append([years_ago, chart.date, song.rank, song.artist,
                                song.title, *near])
    finally:
        memory.close()
        write_missing(args.data / f"missing{suffix}.csv", missing)

    if args.command == "sync":
        on = " on YouTube" if on_youtube else ""
        if problems:
            notify(f"Some playlists were not updated{on}.\n" + "\n".join(problems),
                   urgent=True)
        if summary:
            later = "\nContinues tomorrow: " + ", ".join(paused) if paused else ""
            notify(f"{len(summary)} playlists updated{on}, {total_new} new songs in the "
                   "charts since last week:\n" + "\n".join(summary) + later)
        # A YouTube sign-in does not end as long as it is used.
        if not on_youtube and age >= spotify.WARN_AFTER_DAYS:
            notify(f"The Spotify sign-in is {age} days old and ends after about 180. "
                   "Sign in again soon.", urgent=True)
    return 1 if problems else 0


def run(args: argparse.Namespace, notify: Notifier) -> int:
    if args.command == "login":
        api = client(args)
        if isinstance(api, youtube.YouTube):
            api.login()
        else:
            api.login(manual=args.manual)
        print("Signed in.")
        return 0
    if args.date is None:
        today = dt.date.today()
        args.date = latest_saturday(today) if args.service == "youtube" else today
    available = [n for n in args.years_ago
                 if charts.years_before(args.date, n).year >= charts.FIRST_YEAR]
    for years_ago in set(args.years_ago) - set(available):
        print(f"{years_ago} years ago: skipped, weekly charts start in "
              f"{charts.FIRST_YEAR}")
    args.years_ago = available
    source = charts.Charts(args.data / "pages")
    with single_run(args.data):
        if args.command == "chart":
            return show_charts(args, source)
        return update(args, source, notify)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m timemachine")
    parser.add_argument("--data", type=Path, default=ROOT / "data",
                        help="directory for cache, sign-in, state and reports")
    commands = parser.add_subparsers(dest="command", required=True)
    login = commands.add_parser("login", help="sign in to Spotify or YouTube")
    login.add_argument("--manual", action="store_true",
                       help="Spotify: paste the redirect address (for SSH/headless use)")
    for name, text in (("chart", "show the charts, search nothing"),
                       ("match", "search the songs, change no playlist"),
                       ("sync", "search, then create or update the playlists")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--years-ago", type=parse_years_ago, default=DECADES)
        command.add_argument("--date", type=dt.date.fromisoformat,
                             default=None, help="pretend today is this day")
        command.add_argument("--limit", type=int, default=50,
                             help="most songs per playlist (a shorter chart gives fewer)")
        if name != "chart":
            command.add_argument("--retry-misses", action="store_true")
            command.add_argument("--verbose", action="store_true",
                                 help="show which track each song was matched to")
            command.add_argument("--private", action="store_true",
                                 help="make newly created playlists private")
    for command in (login, *(commands.choices[name] for name in ("match", "sync"))):
        command.add_argument("--service", choices=("spotify", "youtube"),
                             default="spotify")
    commands.choices["chart"].set_defaults(service="spotify")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_env(ROOT / ".env")
    job = "YouTube update" if args.service == "youtube" else "weekly update"
    notify = Notifier(os.environ.get("NTFY_URL") if args.command == "sync" else None)
    try:
        return run(args, notify)
    except (ServiceError, AlreadyRunning) as error:
        print(f"Error: {error}", file=sys.stderr)
        notify(f"The {job} failed: {error}", urgent=True)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        # Details go to the log only; the notification names the kind of error.
        notify(f"The {job} crashed: {type(error).__name__}", urgent=True)
        raise


if __name__ == "__main__":
    sys.exit(main())
