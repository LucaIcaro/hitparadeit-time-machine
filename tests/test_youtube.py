import contextlib
import datetime as dt
import io
import json
import random
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from tests.test_timemachine import song, table_page, temp
from timemachine import __main__ as cli
from timemachine import charts, matching, service, store, sync, youtube


def video(vid, title, channel="Someone", description="", **extra):
    return {"id": vid, "status": {"privacyStatus": "public"}, "contentDetails": {},
            "snippet": {"title": title, "channelTitle": channel,
                        "description": description}, **extra}


def topic(vid, title, artist):
    return video(vid, title, f"{artist} - Topic",
                 f"Provided to YouTube by X\n\n{title} · {artist}\n\nAlbum\n")


class FakeServer:
    """Behaves like the API, including the two daily allowances."""

    def __init__(self, videos=(), searches=100, units=10_000):
        self.videos = {v["id"]: v for v in videos}
        self.searches, self.units = searches, units
        self.playlists, self.entries, self.log, self.serial = {}, [], [], 0

    def __call__(self, request):
        url = urlsplit(request.full_url)
        path = url.path.removeprefix("/youtube/v3")
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = json.loads(request.data) if request.data else {}
        method = request.get_method()
        self.log.append((method, path))
        if path == "/search":
            self.searches -= 1
            if self.searches < 0:
                return self.refuse()
            words = set(matching.normalize(params["q"]).split())
            hits = [v for v in self.videos.values() if words & set(
                matching.normalize(v["snippet"]["title"]).split())]
            return self.answer({"items": [{"id": {"videoId": v["id"]}} for v in hits]})
        self.units -= 1 if method == "GET" else 50
        if self.units < 0:
            return self.refuse()
        return self.answer(getattr(self, f"{method}_{path[1:]}")(params, body))

    def answer(self, body):
        return 200, {}, json.dumps(body).encode()

    def refuse(self):
        return 403, {}, b'{"error": {"errors": [{"reason": "quotaExceeded"}]}}'

    def GET_videos(self, params, _):
        return {"items": [self.videos[i] for i in params["id"].split(",")
                          if i in self.videos]}

    def GET_playlists(self, *_):
        return {"items": list(self.playlists.values())}

    def POST_playlists(self, _, body):
        made = {"id": f"P{len(self.playlists)}", **body}
        self.playlists[made["id"]] = made
        return made

    def PUT_playlists(self, _, body):
        self.playlists[body["id"]].update(body)
        return body

    def GET_playlistItems(self, params, _):  # in pages of two, to exercise paging
        start = int(params.get("pageToken", 0))
        page = {"items": self.entries[start:start + 2]}
        if start + 2 < len(self.entries):
            page["nextPageToken"] = str(start + 2)
        return page

    def POST_playlistItems(self, _, body):
        self.serial += 1
        entry = {"id": f"I{self.serial}", **body}
        assert body["snippet"]["position"] <= len(self.entries)
        self.entries.insert(body["snippet"]["position"], entry)
        return entry

    def PUT_playlistItems(self, _, body):
        self.DELETE_playlistItems({"id": body["id"]}, None)
        assert body["snippet"]["position"] <= len(self.entries)
        self.entries.insert(body["snippet"]["position"], body)
        return body

    def DELETE_playlistItems(self, params, _):
        before = len(self.entries)
        self.entries = [e for e in self.entries if e["id"] != params["id"]]
        assert len(self.entries) == before - 1
        return {}

    def order(self):
        return [e["snippet"]["resourceId"]["videoId"] for e in self.entries]


def signed_in(directory, opener):
    path = directory / "youtube-token.json"
    path.write_text(json.dumps({"access_token": "a", "refresh_token": "r",
                                "expires_at": 9e12, "signed_in_at": 5}))
    return youtube.YouTube("id", "secret", path, opener=opener, sleep=lambda _: None)


class EditTests(unittest.TestCase):
    def apply(self, current, wanted):
        result = list(current)
        for edit in youtube.plan_edits(current, wanted):
            if edit.action != "insert":
                result.remove((edit.item, edit.video))
            if edit.action != "delete":
                result.insert(edit.position, (edit.item, edit.video))
        return [video for _, video in result]

    def test_always_reaches_the_wanted_order(self):
        rng = random.Random(1)
        for _ in range(2000):
            pool = [str(n) for n in range(rng.randint(1, 12))]
            current = [(f"i{n}", rng.choice(pool)) for n in range(rng.randint(0, 12))]
            wanted = rng.sample(pool, rng.randint(0, len(pool)))
            self.assertEqual(self.apply(current, wanted), wanted)

    def test_makes_the_fewest_changes(self):
        current = [("1", "a"), ("2", "b"), ("3", "c"), ("4", "d")]
        self.assertEqual(youtube.plan_edits(current, list("abcd")), [])
        self.assertEqual(youtube.plan_edits(current, list("bcda")),
                         [youtube.Edit("move", "a", "1", 3)])
        self.assertEqual([e.action for e in youtube.plan_edits(current, list("axcd"))],
                         ["delete", "insert"])


class VideoTests(unittest.TestCase):
    def best(self, wanted, *videos):
        tracks = [t for v in videos for t in youtube.tracks_from_video(v)]
        return matching.find_track(wanted, lambda _: tracks, matching.few_queries)

    def test_ordinary_uploads(self):
        for title, channel in (
                ("Domenico Modugno - Volare (Official Video) [HD]", "RaiPlay"),
                ("Volare - Domenico Modugno 1958", "nonno vinile"),
                ("DOMENICO MODUGNO: Volare (testo)", "x"),
                ("Volare", "DomenicoModugnoVEVO")):
            self.assertTrue(self.best(song(), video("v", title, channel)).accepted, title)

    def test_refuses_covers_and_other_artists(self):
        for title in ("Volare - Domenico Modugno (cover by Me)", "Karaoke Volare",
                      "Domenico Modugno - Volare (Base musicale)",
                      "Gipsy Kings - Volare", "Domenico Modugno - Piove"):
            self.assertFalse(self.best(song(), video("v", title)).accepted, title)

    def test_noise_words_inside_a_title_are_kept(self):
        wanted = song("Video killed the radio star", "Buggles")
        match = self.best(wanted, video("v", "Buggles - Video killed the radio star (HD)"))
        self.assertGreater(match.score, 0.95)

    def test_official_audio_is_preferred(self):
        match = self.best(song(), video("fan", "Domenico Modugno - Volare"),
                          topic("official", "Volare", "Domenico Modugno"))
        self.assertEqual((match.uri, match.score), ("official", 1.0))
        release = video("r", "Volare", "Release - Topic",
                        "Provided to YouTube by X\n\nVolare · Domenico Modugno\n\nAlbum")
        self.assertTrue(self.best(song(), release).accepted)

    def test_other_versions_rank_below_the_original(self):
        original = topic("original", "Volare", "Domenico Modugno")
        for extra in ("Acoustic", "1987 Version", "Extended Version", "Tradução"):
            other = topic("other", f"Volare ({extra})", "Domenico Modugno")
            self.assertEqual(self.best(song(), other, original).uri, "original", extra)

    def test_at_most_two_searches(self):
        for wanted in (song("A/B|C", "X & Y", ("D",)), song()):
            asked = matching.few_queries(wanted)
            self.assertLessEqual(len(asked), 2)
            self.assertFalse(set('|"/-') & set("".join(asked)))

    def test_playable_in_italy(self):
        def limited(rule):
            return video("v", "t", contentDetails={"regionRestriction": rule})
        self.assertTrue(youtube.is_playable(video("v", "t")))
        self.assertTrue(youtube.is_playable(limited({"allowed": ["IT", "FR"]})))
        for blocked in (limited({"blocked": ["IT"]}), limited({"allowed": ["FR"]}),
                        video("v", "t", status={"privacyStatus": "private"})):
            self.assertFalse(youtube.is_playable(blocked))

    def test_override_links(self):
        for link in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=x",
                     "https://youtu.be/dQw4w9WgXcQ?si=1", "dQw4w9WgXcQ"):
            self.assertEqual(youtube.video_id(link), "dQw4w9WgXcQ")
        with self.assertRaises(ValueError):
            youtube.video_id("https://open.spotify.com/track/1")


class SignInTests(unittest.TestCase):
    def login(self, *answers):
        replies = [(200, {"device_code": "d", "user_code": "ABCD", "interval": 5,
                          "verification_url": "https://google.com/device"}), *answers]

        def opener(_):
            status, body = replies.pop(0)
            return status, {}, json.dumps(body).encode()

        self.slept, self.output = [], []
        api = youtube.YouTube("id", "secret", temp(self) / "t.json", opener=opener,
                              sleep=self.slept.append)
        api.login(self.output.append)
        return api

    def test_device_sign_in(self):
        api = self.login((428, {"error": "authorization_pending"}),
                         (403, {"error": "slow_down"}),
                         (200, {"access_token": "a", "refresh_token": "r"}))
        self.assertIn("ABCD", self.output[0])
        self.assertEqual(self.slept, [5, 5, 10])
        self.assertEqual(json.loads(api.token_path.read_text())["refresh_token"], "r")
        self.assertEqual(api.token_path.stat().st_mode & 0o777, 0o600)

    def test_warns_about_a_short_sign_in(self):
        self.login((200, {"access_token": "a", "refresh_token": "r",
                          "refresh_token_expires_in": 604800}))
        self.assertIn("after 7 days", self.output[-1])

    def test_refusal(self):
        with self.assertRaisesRegex(service.AuthError, "access_denied"):
            self.login((403, {"error": "access_denied"}))


class ClientTests(unittest.TestCase):
    def test_a_failed_insert_is_not_repeated(self):
        calls = []

        def opener(request):
            calls.append(request.get_method())
            return (500, {}, b"") if request.get_method() == "POST" else (200, {}, b"{}")

        api = signed_in(temp(self), opener)
        with self.assertRaises(service.ServiceError):
            api.replace_items("P", ["v"])
        self.assertEqual(calls, ["GET", "POST"])

    def test_replies_are_kept_out_of_error_messages(self):
        api = signed_in(temp(self), lambda _: (400, {}, b'{"private": "detail"}'))
        with (contextlib.redirect_stderr(io.StringIO()) as log,
              self.assertRaises(service.ServiceError) as caught):
            api.own_playlists()
        self.assertNotIn("detail", str(caught.exception))
        self.assertIn("detail", log.getvalue())

    def test_report_cells_cannot_be_formulas(self):
        path = temp(self) / "missing.csv"
        cli.write_missing(path, [[10, "=HYPERLINK(1)", "Volare"]])
        self.assertIn("10,'=HYPERLINK(1),Volare", path.read_text())

    def test_an_aborted_insert_is_retried(self):
        aborted = (409, {}, b'{"error": {"errors": [{"reason": "SERVICE_UNAVAILABLE"}]}}')
        answers = [(200, {}, b"{}"), aborted, (200, {}, b"{}")]
        api = signed_in(temp(self), lambda _: answers.pop(0))
        self.assertTrue(api.replace_items("P", ["v"]))
        self.assertEqual(answers, [])

    def test_retries_of_an_aborted_insert_end(self):
        calls = []

        def opener(request):
            calls.append(request.get_method())
            if request.get_method() == "GET":
                return 200, {}, b"{}"
            return 409, {}, b"SERVICE_UNAVAILABLE"

        api = signed_in(temp(self), opener)
        with (contextlib.redirect_stderr(io.StringIO()),
              self.assertRaises(service.ServiceError)):
            api.replace_items("P", ["v"])
        self.assertEqual(calls.count("POST"), 4)

    def test_daily_limit_reported_as_429(self):
        answer = (429, {}, b'{"error": {"message": "limit SearchQueriesPerDay"}}')
        with self.assertRaises(service.QuotaExceeded):
            signed_in(temp(self), lambda _: answer).search_tracks("x")

    def test_allowances_are_separate_and_not_asked_twice(self):
        server = FakeServer(searches=0)
        api = signed_in(temp(self), server)
        for _ in range(2):
            with self.assertRaises(service.QuotaExceeded):
                api.search_tracks("x")
        self.assertEqual(len(server.log), 1)
        self.assertEqual(api.own_playlists(), [])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.data = temp(self)
        # table_page: "Titolo 1" to "Titolo 12" by "A / B"
        self.videos = [topic(f"v{n}", f"Titolo {n}", "A") for n in range(1, 13)]

    def run_sync(self, server, date="2026-06-10"):
        weeks = "<a href=86/hp860607.htm><a href=86/hp860614.htm>"
        pages = {"hp_weeks/hpw_1986.htm": weeks,
                 "hp_weeks/86/hp860607.htm": table_page()}
        source = charts.Charts(self.data / "pages", delay=0,
                               download=lambda p: (200, pages[p].encode()))
        self.sent, output = [], io.StringIO()
        args = ["--data", str(self.data), "sync", "--service", "youtube",
                "--years-ago", "40"]
        real_date = dt.date

        class Today(real_date):
            @classmethod
            def today(cls):
                return real_date.fromisoformat(date)

        with (mock.patch.object(cli, "client",
                                return_value=signed_in(self.data, server)),
              mock.patch.object(cli, "load_env"),
              mock.patch.object(cli.dt, "date", Today),
              mock.patch.object(cli.charts, "Charts", return_value=source),
              mock.patch.object(cli, "Notifier", return_value=lambda text, urgent=False:
                                self.sent.append((text, urgent))),
              contextlib.redirect_stdout(output), contextlib.redirect_stderr(output)):
            code = cli.main(args)
        self.output = output.getvalue()
        return code

    def test_latest_saturday(self):
        for day, saturday in ((6, 6), (7, 6), (12, 6), (13, 13)):
            self.assertEqual(cli.latest_saturday(dt.date(2026, 6, day)),
                             dt.date(2026, 6, saturday))

    def test_searches_run_out_then_resume(self):
        server = FakeServer(self.videos, searches=5)
        self.assertEqual(self.run_sync(server), 0)
        self.assertIn("continues tomorrow", self.output)
        self.assertEqual((server.playlists, self.sent), ({}, []))
        server.searches = 100
        self.assertEqual(self.run_sync(server, "2026-06-11"), 0)  # same week's chart
        self.assertEqual(server.order(), [f"v{n}" for n in range(1, 13)])
        self.assertEqual(server.searches, 100 - 7)  # the first five were remembered
        self.assertIn("40 years ago (07/06/1986): 12/12", self.sent[0][0])
        self.assertFalse(any(text for text, _ in self.sent if "sign-in" in text))

    def test_changes_run_out_then_resume_then_nothing_to_do(self):
        server = FakeServer(self.videos, units=320)
        self.assertEqual(self.run_sync(server), 0)
        self.assertEqual((len(server.order()), self.sent), (5, []))
        server.units = 10_000
        self.assertEqual(self.run_sync(server), 0)
        self.assertEqual(server.order(), [f"v{n}" for n in range(1, 13)])
        self.assertEqual(len(server.playlists), 1)
        server.log.clear()
        self.assertEqual(self.run_sync(server), 0)
        self.assertEqual({method for method, _ in server.log}, {"GET"})
        self.assertNotIn(("GET", "/search"), server.log)
        self.assertEqual(self.sent, [])
        self.assertIn("no change", self.output)

    def test_an_old_title_is_replaced(self):
        server = FakeServer(self.videos)
        self.run_sync(server)
        server.playlists["P0"]["snippet"]["title"] = "An earlier name"
        server.log.clear()
        self.run_sync(server)
        self.assertEqual(server.playlists["P0"]["snippet"]["title"],
                         "Italy Top Hits: This Week 40 Years Ago")
        self.assertEqual([call for call in server.log if call[0] != "GET"],
                         [("PUT", "/playlists")])
        self.assertEqual(len(server.playlists), 1)

    def test_deleted_video_is_replaced(self):
        server = FakeServer(self.videos)
        self.run_sync(server)
        del server.videos["v3"]
        server.videos["new"] = topic("new", "Titolo 3", "A")
        self.run_sync(server)
        self.assertEqual(server.order()[:4], ["v1", "v2", "new", "v4"])

    def test_forget_unplayable_keeps_the_rest(self):
        memory = store.Store(self.data / "x.db")
        self.addCleanup(memory.close)
        songs = [song("One"), song("Two")]
        for entry in songs:
            memory.put_match(store.song_key(entry),
                             matching.Match(entry.title, "", "", 1.0, True))
        sync.forget_unplayable(songs, memory, lambda ids: {"One"})
        self.assertEqual([memory.get_match(store.song_key(s))[0] for s in songs],
                         [True, False])


if __name__ == "__main__":
    unittest.main()
