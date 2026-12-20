# hitparadeit-time-machine

Keeps Spotify playlists of what Italy listened to in this week 10, 20, 30, 40, 50, 60
and 70 years ago, from the weekly charts of [hitparadeitalia.it](https://hitparadeitalia.it/).
The playlists are called `Italian top music N years ago` and hold the top 50 of that
week's chart, or the whole chart when it is shorter (the 1980s-2000s charts have 20).

Weekly charts start in 1959, so the "70 years ago" playlist begins in 2029.
Needs Python 3.10+ and nothing else.

## Setup

1. Create an app in the [Spotify developer dashboard](https://developer.spotify.com/dashboard)
   (the owner needs Premium) with the redirect URI `http://127.0.0.1:8888/callback`.
2. Put the credentials in `.env` (ignored by git):

       SPOTIFY_CLIENT_ID=...
       SPOTIFY_CLIENT_SECRET=...

3. Sign in: `python3 -m timemachine login`, or `login --manual` over SSH.
   Spotify expires the sign-in after six months: run it again then.

## Use

    python3 -m timemachine chart --years-ago 50     # show the chart, no Spotify
    python3 -m timemachine match                    # search, change nothing
    python3 -m timemachine sync                     # create or update playlists

`--date 2027-03-06` pretends it is another day; `--limit 20` makes shorter playlists.
`sync` overwrites the content of your playlists with those names.

Songs not found are listed in `data/missing.csv`. To correct one, add it to
`data/overrides.csv` with columns `artist,title,uri` (a Spotify track link, or `skip`)
and run `sync` again.

## Being polite to the site

The site blocks bursts of requests. Pages are downloaded once, at least 20 seconds
apart, and downloads stop at the first refusal. A normal week needs a handful.

## Tests

    python3 -m unittest
