import contextlib
import datetime as dt
import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from timemachine import __main__ as cli
from timemachine import charts, matching, net, notify, service, spotify, store, sync


def track(name, artist, uri="spotify:track:1", album=""):
    return {"name": name, "uri": uri, "artists": [{"name": artist}],
            "album": {"name": album}}


def song(title="Volare", artist="Domenico Modugno", originals=()):
    return charts.Song(1, title, artist, originals)


def temp(test):
    directory = tempfile.TemporaryDirectory()
    test.addCleanup(directory.cleanup)
    return Path(directory.name)


def card_page(count=12):
    return "".join(
        f"<li><div class=chart-row><span class=brano-dettagli-titolo>T{i} (Orig)</span>"
        "<span class=brano-dettagli-artista>A</span></div></li>" for i in range(count))


def table_page(count=12):
    return "<table><tr><td><b>Pos.</b></td><td>x</td><td>y</td><td>z</td></tr>" + "".join(
        f"<tr bgcolor=#fff><td align=center><b> {i}</b></td><td> ^</td>"
        f"<td><a href=x>Titolo {i}</td><td>A / B</td></tr>\n"
        for i in range(1, count + 1)) + "</table>"


class ChartTests(unittest.TestCase):
    def test_both_layouts(self):
        cards, table = charts.parse_chart(card_page()), charts.parse_chart(table_page())
        self.assertEqual((cards[0].title, cards[0].originals), ("T0", ("Orig",)))
        self.assertEqual((table[-1].rank, table[-1].title, table[-1].artist),
                         (12, "Titolo 12", "A / B"))

    def test_broken_page(self):
        with self.assertRaises(charts.ChartError):
            charts.parse_chart("<table></table>")

    def test_index_formats(self):
        self.assertEqual(
            charts.parse_index(1966, "<a href=hps19661217.html>"),
            {dt.date(1966, 12, 17): "hp_weeks/1966/hps19661217.html"})
        self.assertEqual(
            charts.parse_index(2006, '<A HREF="06/hp061216.htm">'),
            {dt.date(2006, 12, 16): "hp_weeks/06/hp061216.htm"})

    def test_leap_day(self):
        self.assertEqual(charts.years_before(dt.date(2028, 2, 29), 10),
                         dt.date(2018, 2, 28))

    def source(self, pages):
        self.asked = []

        def download(path):
            self.asked.append(path)
            value = pages[path]
            return (value, b"") if isinstance(value, int) else (200, value.encode())

        return charts.Charts(temp(self), delay=0, download=download)

    def test_closest_chart_across_new_year_and_cache(self):
        source = self.source({
            "hp_weeks/hpw_1986.htm": "<a href=86/hp861227.htm>",
            "hp_weeks/hpw_1987.htm": "<a href=87/hp870103.htm>",
            "hp_weeks/87/hp870103.htm": table_page()})
        for _ in range(2):
            self.assertEqual(source.chart_for(dt.date(1986, 12, 31)).date,
                             dt.date(1987, 1, 3))
        self.assertEqual(len(self.asked), 3)

    def test_stops_after_a_refusal(self):
        source = self.source({"hp_weeks/1966/index.html": 403})
        for _ in range(2):
            with self.assertRaises(charts.BlockedError):
                source.chart_for(dt.date(1966, 6, 1))
        self.assertEqual(len(self.asked), 1)

    def test_bad_download_is_not_cached(self):
        source = self.source({"hp_weeks/1966/index.html": "nothing here"})
        for _ in range(2):
            with self.assertRaises(charts.ChartError):
                source.chart_for(dt.date(1966, 6, 1))
        self.assertEqual(len(self.asked), 2)


class MatchingTests(unittest.TestCase):
    def test_accepts_variants(self):
        for found in (track("Volare - Remastered 2010", "Domenico Modugno"),
                      track("Volare (Nel blu)", "Modugno")):
            self.assertTrue(matching.score_track(song(), found).accepted, found)

    def test_rejects_wrong_artist_and_karaoke(self):
        for found in (track("Volare", "Dean Martin"),
                      track("Volare", "Domenico Modugno", album="Karaoke Hits")):
            self.assertFalse(matching.score_track(song(), found).accepted, found)

    def test_joined_artists_and_original_title(self):
        wanted = song("Scandalo al sole", "Percy Faith & X", ("A summer place",))
        self.assertFalse(matching.score_track(
            wanted, track("Theme from A Summer Place", "Percy Faith")).accepted)
        self.assertTrue(matching.score_track(
            wanted, track("A Summer Place", "Percy Faith")).accepted)

    def test_duo_listed_under_a_joined_name(self):
        wanted = song("Amami amami", "Mina / Adriano Celentano")
        self.assertTrue(matching.score_track(
            wanted, track("Amami amami", "MINACELENTANO")).accepted)
        self.assertFalse(matching.score_track(
            wanted, track("Amami amami", "Celentano Mina Fan Club Orchestra")).accepted)

    def test_alternative_titles_and_bonus_tracks(self):
        both = song("Una bambolina che fa no, no, no...|La poupee qui fait non", "Michel")
        self.assertTrue(matching.score_track(
            both, track("La poupee qui fait non", "Michel")).accepted)
        self.assertTrue(matching.score_track(
            song("Hey miss Payne", "Chequers"),
            track("Hey Miss Payne - Bonus Track", "Chequers")).accepted)

    def test_studio_version_beats_live(self):
        results = [track("Volare - Live", "Domenico Modugno", "live"),
                   track("Volare", "Domenico Modugno", "studio")]
        self.assertEqual(matching.find_track(song(), lambda q: results).uri, "studio")

    def test_falls_back_to_looser_queries(self):
        asked = []

        def search(query):
            asked.append(query)
            if query.startswith("track:"):
                return []
            return [track("Volare", "Domenico Modugno")]

        self.assertTrue(matching.find_track(song(), search).accepted)
        self.assertEqual(len(asked), 2)


class FakeSpotify:
    def __init__(self, playlists=()):
        self.lists, self.created, self.items = list(playlists), 0, {}

    def own_playlists(self):
        return self.lists

    def playlist_url(self, playlist_id):
        return f"https://list/{playlist_id}"

    def create_playlist(self, name, description, public):
        self.created += 1
        made = {"id": "new", "name": name}
        self.lists.append(made)
        return made

    def replace_items(self, playlist_id, uris):
        self.items[playlist_id] = uris
        return True

    def set_details(self, playlist_id, name, description):
        self.name, self.description = name, description


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.store = store.Store(temp(self) / "state.db")
        self.addCleanup(self.store.close)

    def test_weekly_update_reuses_the_playlist(self):
        api = FakeSpotify()
        for day, uris in ((10, ["a"]), (17, ["b"])):
            sync.Publisher(api, self.store).publish(
                50, dt.date(1976, 12, day), sync.Result(1, uris))
        self.assertEqual((api.created, api.items["new"]), (1, ["b"]))
        self.assertEqual(api.name, "Italy Top Hits: This Week 50 Years Ago")
        self.assertIn("17/12/1976", api.description)

    def test_a_stored_playlist_is_renamed_not_recreated(self):
        api = FakeSpotify([{"id": "old", "name": "An earlier name"}])
        self.store.put_playlist(50, "old")
        sync.Publisher(api, self.store).publish(
            50, dt.date(1976, 12, 18), sync.Result(1, ["a"]))
        self.assertEqual((api.created, list(api.items)), (0, ["old"]))
        self.assertEqual(api.name, "Italy Top Hits: This Week 50 Years Ago")

    def test_empty_result_leaves_playlist_alone(self):
        api = FakeSpotify()
        self.assertIsNone(sync.Publisher(api, self.store).publish(
            50, dt.date(1976, 1, 1), sync.Result(1)))
        self.assertEqual(api.created, 0)

    def test_matches_are_cached(self):
        calls = []

        def search(query):
            calls.append(query)
            return []

        sync.match_songs([song()], search, self.store, {})
        first = len(calls)
        sync.match_songs([song()], search, self.store, {})
        self.assertEqual(len(calls), first)
        later = time.time() + store.RETRY_MISSES_AFTER + 60
        with mock.patch("timemachine.store.time.time", return_value=later):
            sync.match_songs([song()], search, self.store, {})
        self.assertEqual(len(calls), 2 * first)

    def test_playlist_follows_the_chart_order_and_reorders(self):
        def search(query):
            title = query.split('"')[1] if query.startswith("track:") else query
            if "Nowhere" in title:
                return []
            return [track(title, "A", f"uri:{title}")]

        chart = [charts.Song(i, name, "A") for i, name in
                 enumerate(["Alpha one", "Nowhere two", "Gamma three", "Alpha one"], 1)]
        api = FakeSpotify()
        publisher = sync.Publisher(api, self.store)
        later = [charts.Song(i, name, "A") for i, name in
                 enumerate(["Gamma three", "Alpha one", "Delta four"], 1)]
        for songs in (chart, later):
            result = sync.match_songs(songs, search, self.store, {})
            publisher.publish(10, dt.date(2016, 12, 17), result)
            if songs is chart:
                # The gap is skipped and the repeated song appears once, at its best rank.
                self.assertEqual(api.items["new"], ["uri:Alpha one", "uri:Gamma three"])
        # Next week's chart reorders the same playlist.
        self.assertEqual(api.items["new"],
                         ["uri:Gamma three", "uri:Alpha one", "uri:Delta four"])
        self.assertEqual(api.created, 1)

    def test_few_matches_leave_the_playlist_alone(self):
        api = FakeSpotify()
        result = sync.Result(3, ["a"], missing=[(song(), None)] * 2)
        self.assertIsNone(sync.Publisher(api, self.store).publish(
            50, dt.date(1976, 1, 1), result))
        self.assertEqual(api.created, 0)


class NetTests(unittest.TestCase):
    def serve(self, status, headers, body=b""):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                with contextlib.suppress(ConnectionError):
                    self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return urllib.request.Request(f"http://127.0.0.1:{server.server_port}/"), seen

    def test_redirects_are_not_followed(self):
        request, seen = self.serve(302, {"Location": "/elsewhere"})
        self.assertEqual(net.fetch(request)[0], 302)
        # Not even to an allowed host when it is not HTTPS.
        self.assertEqual(net.fetch(request, ["127.0.0.1"])[0], 302)
        self.assertEqual(seen, ["/", "/"])

    def test_response_size_is_limited(self):
        request, _ = self.serve(200, {}, b"x" * 50)
        self.assertEqual(len(net.fetch(request)[2]), 50)
        with mock.patch.object(net, "MAX_BYTES", 10), self.assertRaises(OSError):
            net.fetch(request)


class NotifyTests(unittest.TestCase):
    def test_failures_do_not_propagate(self):
        def broken(request):
            raise urllib.error.URLError("down")

        with contextlib.redirect_stderr(io.StringIO()) as log:
            notify.Notifier("https://ntfy.example/topic", send=broken)("hello")
        self.assertNotIn("topic", log.getvalue())

    def test_needs_https(self):
        with self.assertRaises(ValueError):
            notify.Notifier("http://ntfy.example/topic")


class CommandTests(unittest.TestCase):
    def run_sync(self, data, api):
        sent = []
        pages = {"hp_weeks/hpw_1986.htm": "<a href=86/hp860607.htm>",
                 "hp_weeks/86/hp860607.htm": table_page()}

        def download(path):
            return (200, pages[path].encode()) if path in pages else (404, b"")

        source = charts.Charts(data / "pages", delay=0, download=download)
        args = ["--data", str(data), "sync", "--date", "2026-06-06",
                "--years-ago", "30,40,70"]
        notifier = mock.Mock(side_effect=lambda text, urgent=False: sent.append(
            (text, urgent)))
        with (mock.patch.object(cli, "client", return_value=api),
              mock.patch.object(cli, "load_env"),
              mock.patch.object(cli.charts, "Charts", return_value=source),
              mock.patch.object(cli, "Notifier", return_value=notifier),
              contextlib.redirect_stdout(io.StringIO()),
              contextlib.redirect_stderr(io.StringIO())):
            return cli.main(args), sent

    def api(self):
        api = FakeSpotify()
        api.sign_in_age_days = lambda: 160
        api.search_tracks = lambda query: [
            track(f"Titolo {i}", "A", f"uri{i}") for i in range(1, 13)]
        return api

    def test_one_failing_decade_does_not_stop_the_others(self):
        api = self.api()
        code, sent = self.run_sync(temp(self), api)
        self.assertEqual((code, api.created, len(api.items["new"])), (1, 1, 12))
        self.assertIn("30 years ago", sent[0][0])
        self.assertIn("40 years ago (", sent[1][0])
        self.assertIn("12/12 songs, 0 new", sent[1][0])
        self.assertIn("160 days", sent[2][0])

    def test_counts_songs_new_since_last_week(self):
        def chart(*titles):
            return "<table>" + "".join(
                f"<tr><td>{i}</td><td>^</td><td>{title}</td><td>A</td></tr>"
                for i, title in enumerate(titles, 1)) + "</table>"

        before = [f"Titolo {i}" for i in range(1, 13)]
        weeks = "<a href=86/hp860531.htm><a href=86/hp860607.htm>"
        pages = {"hp_weeks/hpw_1986.htm": weeks,
                 "hp_weeks/86/hp860531.htm": chart(*before),
                 # two newcomers, the rest in a different order
                 "hp_weeks/86/hp860607.htm": chart("Nuovo", "Altro", *before[9::-1])}
        source = charts.Charts(temp(self), delay=0,
                               download=lambda p: (200, pages[p].encode()))
        args = cli.build_parser().parse_args(["sync", "--date", "2026-06-06"])
        songs = source.chart_for(dt.date(1986, 6, 6)).songs
        self.assertEqual(cli.new_songs(source, args, 40, songs), 2)

    def test_expired_sign_in_is_notified(self):
        api = self.api()
        api.search_tracks = mock.Mock(side_effect=service.AuthError("sign in again"))
        code, sent = self.run_sync(temp(self), api)
        self.assertEqual((code, sent[-1]),
                         (2, ("The weekly update failed: sign in again", True)))

    def test_second_run_is_refused(self):
        data = temp(self)
        with cli.single_run(data):
            code, _ = self.run_sync(data, self.api())
        self.assertEqual(code, 2)


class ClientTests(unittest.TestCase):
    def client(self, responses):
        path = temp(self) / "token.json"
        path.write_text(json.dumps({"access_token": "a", "refresh_token": "r",
                                    "expires_at": 9e12, "signed_in_at": 5}))
        self.sent, self.slept = [], []

        def opener(request):
            self.sent.append(request)
            status, headers, body = responses.pop(0)
            return status, headers, json.dumps(body).encode()

        return spotify.Spotify("id", "secret", path, opener=opener,
                               sleep=self.slept.append)

    def test_refreshes_and_keeps_refresh_token(self):
        api = self.client([(401, {}, {}), (200, {}, {"access_token": "b"}),
                           (200, {}, {"id": "me"})])
        self.assertEqual(api.me(), {"id": "me"})
        saved = json.loads(api.token_path.read_text())
        self.assertEqual((saved["refresh_token"], saved["signed_in_at"]), ("r", 5))
        self.assertEqual(os.stat(api.token_path).st_mode & 0o777, 0o600)

    def test_token_errors_hide_the_response(self):
        api = self.client([(401, {}, {}), (500, {}, {"detail": "private"})])
        with self.assertRaises(service.AuthError) as caught:
            api.me()
        self.assertNotIn("private", str(caught.exception))

    def test_rate_limit(self):
        api = self.client([(429, {"retry-after": "2"}, {}), (200, {}, {}),
                           (429, {"retry-after": "3600"}, {})])
        api.me()
        self.assertEqual(self.slept, [3])
        with self.assertRaises(service.RateLimited):
            api.me()

    def test_network_failure_while_refreshing_is_a_clean_error(self):
        def opener(request):
            if "/api/token" in request.full_url:
                raise urllib.error.URLError("no route")
            return 401, {}, b"{}"

        api = self.client([])
        api._open = opener
        with self.assertRaisesRegex(service.ServiceError, "reach Spotify"):
            api.me()

    def test_expired_sign_in(self):
        api = self.client([(401, {}, {}), (400, {}, {"error": "invalid_grant"})])
        with self.assertRaisesRegex(service.AuthError, "login"):
            api.me()

    def test_manual_login_checks_state(self):
        api = self.client([])
        with self.assertRaises(service.AuthError):
            api.login(manual=True, output=lambda *_: None,
                      prompt=lambda _: "http://127.0.0.1:8888/callback?code=c&state=bad")

    def test_current_endpoints(self):
        api = self.client([(200, {}, {})] * 2)
        api.replace_items("p", [str(i) for i in range(150)])
        self.assertEqual([(r.method, r.full_url.split("/v1")[1]) for r in self.sent],
                         [("PUT", "/playlists/p/items"), ("POST", "/playlists/p/items")])


if __name__ == "__main__":
    unittest.main()
