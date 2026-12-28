<img src="https://github.com/MikeGawi/spotify_ePiframe/blob/master/assets/spotify.png" width="800">

# Spotify_ePiframe

<img src="https://raw.githubusercontent.com/MikeGawi/spotify_ePiframe/badges/tests.svg" alt="tests"> <img src="https://raw.githubusercontent.com/MikeGawi/spotify_ePiframe/badges/coverage.svg" alt="coverage"> <img src="https://raw.githubusercontent.com/MikeGawi/spotify_ePiframe/badges/ruff.svg" alt="ruff"> <img src="https://raw.githubusercontent.com/MikeGawi/spotify_ePiframe/badges/mypy.svg" alt="mypy"> <img src="https://raw.githubusercontent.com/MikeGawi/spotify_ePiframe/badges/epiframe.svg" alt="ePiframe">

Shows the cover of the song playing on Spotify on [ePiframe](https://github.com/MikeGawi/ePiframe): on the whole
display instead of the photo, or in a tile on the photo. Not affiliated with Spotify.

## Requirements

* ePiframe 2.6 or newer (any display: HDMI, colour or black and white e-Paper)
* A Spotify account with **Premium** that owns the Spotify app of the plugin (Spotify's rule for personal apps, 2026;
  an account of a Premium Duo plan works too)
* Python packages: none besides ePiframe's

## How it works

* A thread of the ePiframe service asks Spotify every `poll_seconds` (10) what plays (Spotify has no push), only
  within the working hours of the frame and only for the chosen `devices` (e.g. the living room speaker, not the
  phone away from home).
* `mode=screen`: the cover fills the display, on its blurred copy, with the title and the artist below; the photos
  wait (the temporary content of ePiframe, like a message). It stays while the music plays and `pause_minutes` (5)
  after it stops, then the same photo comes back. On e-Paper a track is shown after it has played `play_seconds`
  (20: skipping songs doesn't flash the panel) and not sooner than `cover_interval` seconds (180) after the last
  cover. A message sent to the frame isn't covered; *Resume* (Telegram, the WebUI, Home Assistant) ends the cover
  until the next song.
* `mode=tile`: the cover and the title in a tile of the grid (place it on the *Tiles* page of ePiframe; any size,
  also *cells*: any rectangle of cells, the cover beside the title in a wide one, above it in a tall one), checked every
  minute and put on the photo as the other tiles (not more often than `overlay_interval`); "Nothing
  playing" when nothing plays, or no tile then with `show_nothing=0`.
* Problems (no login, no connection) are shown in the ePiframe diagnostics and Home Assistant, a lost login is sent
  to Telegram at once.

## Spotify setup

Spotify lets a personal app be used by its owner and up to 5 other users. The plugin logs in without a server on the
frame: you log in in the browser of your computer and paste the address it went to.

1. Open the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) and log in with the Premium account.
2. *Create app*: any name and description (e.g. "My ePiframe"), **Redirect URI** `http://127.0.0.1:8888/callback`
   (exactly this, or your own `redirect_uri` of the plugin: only `https://...` or `http://127.0.0.1:<port>/...`
   are allowed, not `localhost`), *Which API/SDKs*: **Web API**; accept the terms and save.
3. Copy the **Client ID** of the app (*Settings*). The client secret isn't needed (the login uses PKCE).
4. To show the music of another Spotify account than the owner's: *User Management* of the app, add its name and
   e-mail (at most 5 users).
5. In the ePiframe WebUI: *Plugins - Spotify*: `client_id`, turn the plugin on, *Save*, restart the service.
6. The *Login* tab of the plugin: *Open the login page of Spotify*, log in with the account to show and allow the
   access. The new tab then shows an error page (`127.0.0.1` is your computer, nothing runs there): copy its
   **whole address** and paste it on the *Login* tab, *Log in*.

Spotify ends a login after 180 days: the plugin reports it 14 days before (diagnostics, Home Assistant, Telegram); log
in again on the *Login* tab. The token is kept in `oauth_token.json` in the plugin folder (readable by the service
user only), not in `config.cfg`.

## Installation

On ePiframe 2.6 or newer: *Plugins - Install* in the WebUI, then restart the service (*Tools - Restart Service*).

By hand, on working ePiframe:

* Clone to ePiframe plugins path:
	```
	cd <ePiframe path>/plugins
	git clone https://github.com/MikeGawi/spotify_ePiframe spotify_ePiframe
	```

With the ePiframe DEB package the plugins folder is */var/lib/epiframe/plugins* (owned by the `epiframe` user:
`cd /var/lib/epiframe/plugins` and `sudo -u epiframe git clone ...`).

## Configuration

* Configure with the file [*config.cfg*](https://github.com/MikeGawi/spotify_ePiframe/blob/master/config.cfg) inside
  *ePiframe_path/plugins/spotify_ePiframe* (the entries and their defaults: *default/config.default*)

OR

* In ePiframe WebUI (if enabled) under *Plugins - Spotify*

Check the configuration with `epiframe check-config` and restart the ePiframe service (*Tools - Restart Service*
in the WebUI or `sudo systemctl restart ePiframe`). A change of `mode` needs a restart too.

The plugin folder name must stay a valid Python name (letters, digits, `_`): `spotify_ePiframe`.

## Development

The tests run in the ePiframe environment (a checkout of ePiframe 2.6 or newer, set up with `uv sync`; the test
fixtures are in `epiframe.plugins.testing`; Spotify is mocked):

```
cd <ePiframe checkout>/plugins
git clone https://github.com/MikeGawi/spotify_ePiframe spotify_ePiframe
cd spotify_ePiframe
uv run --project ../.. ruff check . && uv run --project ../.. ruff format --check .
uv run --project ../.. pytest --cov
(cd .. && uv run --project .. mypy --config-file spotify_ePiframe/pyproject.toml -p spotify_ePiframe)
```

The [workflow](.github/workflows/plugin.yml) runs the same on every push and pull request (the shared workflow of
[ePiframe_plugin](https://github.com/MikeGawi/ePiframe_plugin/blob/master/docs/SETUP.md#ci-and-badges)) and keeps
the badges up to date.

## License

The plugin is licensed under the LGPL-2.1 license (see [LICENSE](LICENSE)). Spotify is a trademark of Spotify AB.
