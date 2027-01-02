# hitparadeit-time-machine

Keeps Spotify and, optionally, YouTube Music playlists of what Italy listened to in this week 10, 20, 30, 40, 50 and 60
years ago, taken from the weekly singles charts of [hitparadeitalia.it](https://hitparadeitalia.it/).
The playlists are called `Italy Top Hits: This Week N Years Ago`. Each holds the top 50 of that
week's chart, or the whole chart when it is shorter (the 1980s-2000s charts have 20),
in chart order, and is updated every week. "70 years ago" starts in 2029: weekly charts
only exist from 1959.

> Unofficial hobby project, not affiliated with HitParadeItalia, Spotify or YouTube. The chart
> data belongs to its authors: the program reads a handful of pages a week, keeps them
> in a local cache and does not republish them.

## How it works

For each decade it finds the chart dated closest to today's day and month, reads the
songs, looks each one up on Spotify (trying looser searches when the first fails and
refusing doubtful results), and replaces the content of the playlist. Matches are
remembered. Songs Spotify does not have are listed in `data/missing.csv`.

About 90% of the songs are found; the rest are mostly recordings missing from Spotify.

## Setup

Needs Python 3.12 or newer and nothing else (no packages).

1. Create an app in the [Spotify developer dashboard](https://developer.spotify.com/dashboard)
   (the owner needs Premium) with the redirect URI `http://127.0.0.1:8888/callback`.
2. Copy `.env.example` to `.env` and fill in `SPOTIFY_CLIENT_ID` and
   `SPOTIFY_CLIENT_SECRET`. Git ignores `.env`.
3. Sign in: `python3 -m timemachine login`, or `login --manual` on a machine without a
   browser. Spotify ends a sign-in after six months: run it again then.

### YouTube Music (optional)

Playlists made through the YouTube API appear in both YouTube and YouTube Music.

1. In the [Google Cloud console](https://console.cloud.google.com/) create a project and
   enable "YouTube Data API v3".
2. Set up the OAuth consent screen as External and **publish it ("In production")**. While
   it is in "Testing", Google ends every sign-in after 7 days. Verification is not needed
   for your own use; you will see an "unverified app" warning when signing in.
3. Create an OAuth client of type "TVs and Limited Input devices" and put its values in
   `.env` as `YOUTUBE_CLIENT_ID` and `YOUTUBE_CLIENT_SECRET`.
4. Sign in: `python3 -m timemachine login --service youtube`, then enter the code it
   prints on any device. The account needs a YouTube channel.

YouTube has no permission limited to playlists: the sign-in can manage the whole channel.
Use a separate account if that worries you.

YouTube allows 100 searches and about 200 playlist changes a day. So the program changes
only what differs, stops when the allowance runs out and continues at the next run. The
first fill takes a few days; run it daily.

## Use

    python3 -m timemachine chart --years-ago 50     # show the charts, no Spotify
    python3 -m timemachine match --verbose          # search, change nothing
    python3 -m timemachine sync                     # create or update the playlists

Add `--service youtube` to `match` or `sync` for YouTube.

`--date 2027-03-06` pretends it is another day, `--limit 20` makes shorter playlists and
`--private` makes new playlists private. `sync` **overwrites** the content of your
playlists with these names, including songs you added by hand.

To correct a song, add `artist,title,uri` to `data/overrides.csv` (a Spotify track link,
or `skip`) and run `sync` again. For YouTube the file is `overrides-youtube.csv`, with
video links.

If `NTFY_URL` is set (for example `https://ntfy.sh/<a-long-random-topic>`), `sync` sends
status messages: a failure, a sign-in that is about to expire, and a quiet message after
a normal run, with how many songs are new since last week's chart, so that silence means
the job did not run. They never contain secrets.

## Being polite to the site

The site blocks bursts of requests. Pages are downloaded once, at least 20 seconds apart,
and downloads stop at the first refusal. Past charts never change, so a normal week
needs about six requests. YouTube uses the same downloaded charts.

## Running it weekly on k3s

`deploy/` has everything. The image is built by GitHub Actions when a version tag is
pushed, and `deploy.sh` installs a version only after checking its signed provenance.

    sudo bash deploy/prepare-storage.sh        # once: the data folder
    deploy/create-secret.sh                    # from .env
    GH=/path/to/gh deploy/deploy.sh v0.1.0     # GitHub CLI 2.49+; checks the signature first
    deploy/login.sh ghcr.io/...@sha256:...     # sign in to Spotify inside the cluster
    deploy/login.sh ghcr.io/...@sha256:... youtube
    kubectl -n hitparade create job --from=cronjob/weekly-update first-run

The Spotify job runs on Saturdays and the YouTube job every day (without YouTube, delete
the second job from `deploy/cronjob.yaml`). They run as a non-root user with a read-only filesystem and no
Kubernetes permissions, and may only reach the internet over HTTPS (not your home
network or the cluster). See [SECURITY.md](SECURITY.md).

## Development

    python3 -m unittest
    pip install -r requirements-dev.txt && ruff check . && mypy

## Licence

MIT, see [LICENSE](LICENSE).
