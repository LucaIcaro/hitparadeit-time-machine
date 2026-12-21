# hitparadeit-time-machine

Keeps Spotify playlists of what Italy listened to in this week 10, 20, 30, 40, 50 and 60
years ago, taken from the weekly singles charts of [hitparadeitalia.it](https://hitparadeitalia.it/).
The playlists are called `Italian top music N years ago`. Each holds the top 50 of that
week's chart, or the whole chart when it is shorter (the 1980s-2000s charts have 20),
in chart order, and is updated every week. "70 years ago" starts in 2029: weekly charts
only exist from 1959.

> Unofficial hobby project, not affiliated with HitParadeItalia or Spotify. The chart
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

## Use

    python3 -m timemachine chart --years-ago 50     # show the charts, no Spotify
    python3 -m timemachine match --verbose          # search, change nothing
    python3 -m timemachine sync                     # create or update the playlists

`--date 2027-03-06` pretends it is another day, `--limit 20` makes shorter playlists and
`--private` makes new playlists private. `sync` **overwrites** the content of your
playlists with these names, including songs you added by hand.

To correct a song, add `artist,title,uri` to `data/overrides.csv` (a Spotify track link,
or `skip`) and run `sync` again.

If `NTFY_URL` is set (for example `https://ntfy.sh/<a-long-random-topic>`), `sync` sends
status messages: a failure, a sign-in that is about to expire, and a quiet message after
a normal run, so that silence means the job did not run. They never contain secrets.

## Being polite to the site

The site blocks bursts of requests. Pages are downloaded once, at least 20 seconds apart,
and downloads stop at the first refusal. Past charts never change, so a normal week
needs about six requests.

## Running it weekly on k3s

`deploy/` has everything. The image is built by GitHub Actions when a version tag is
pushed, and `deploy.sh` installs a version only after checking its signed provenance.

    sudo bash deploy/prepare-storage.sh        # once: the data folder
    deploy/create-secret.sh                    # from .env
    GH=/path/to/gh deploy/deploy.sh v0.1.0     # GitHub CLI 2.49+; checks the signature first
    deploy/login.sh ghcr.io/...@sha256:...     # sign in to Spotify inside the cluster
    kubectl -n hitparade create job --from=cronjob/weekly-update first-run

The job runs on Saturdays, as a non-root user with a read-only filesystem and no
Kubernetes permissions, and may only reach the internet over HTTPS (not your home
network or the cluster). See [SECURITY.md](SECURITY.md).

## Development

    python3 -m unittest
    pip install -r requirements-dev.txt && ruff check . && mypy

## Licence

MIT, see [LICENSE](LICENSE).
