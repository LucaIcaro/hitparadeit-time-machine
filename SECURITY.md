# Security

## Reporting a problem

Please use GitHub's private vulnerability reporting (the "Security" tab of this
repository, then "Report a vulnerability"). Do not open a public issue for a
security problem. I will answer within a week.

## What the program handles

- A Spotify client ID and secret, and a Spotify sign-in token with permission to read and
  change **your own playlists only**. They live in `.env` and `data/token.json`, which Git
  ignores. The token file is private to your user.
- Optionally, a Google client ID and secret and a YouTube sign-in token
  (`data/youtube-token.json`). YouTube has no playlists-only permission: this token can
  manage the **whole YouTube channel**, though the program only touches playlists.
- No dependencies at runtime: the program uses only Python's standard library.
- It never forwards credentials on redirects, limits the size of every response, and
  does not write response bodies from sign-in requests to logs.
- Notifications (ntfy) contain a status line only, never tokens or account details.

## What it does not protect

- Anyone who can read `.env` or `data/token.json` can change your playlists. Keep those
  files private; if one leaks, revoke the app in your Spotify account and rotate the
  client secret in the Spotify developer dashboard. For YouTube, revoke the app at
  https://myaccount.google.com/connections and reset the client secret in Google Cloud.
- An ntfy.sh topic is protected only by its name: use a long random one.

## Releases

Container images are built by GitHub Actions from a version tag and carry signed build
provenance. `deploy/deploy.sh` refuses to install an image whose provenance does not
verify.
