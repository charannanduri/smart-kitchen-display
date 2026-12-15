# Kitchen Display

A kitchen dashboard for the **Seeed reTerminal E1001** (7.5" 800×480 black-and-white
e-paper, ESP32-S3), styled after Apple's Home app: the time, weather for today and the
week (with a full weather page), your iCloud appointments, live CTA train countdowns,
your teams' games, breaking news, your Strava workouts, when to leave for your next
appointment (with a code to book the Uber), what your Muse agent needs from you, and
an almanac. It's built so adding a new tile is one small Python file.

**It shows what matters right now.** Tiles appear only when they have something to
say: the calendar when you have plans, your teams on game days, trains when trains
are running, what to wear in the morning, a ride tile before an appointment that's too
far to walk, Muse when it needs you, last night's run at breakfast, a wind or
air-quality chip when it's notable, a black banner for important breaking news (never
stories about deaths). Everything else grows into the space, and when it's busy the
least important tiles step aside. On a quiet evening the page is just a big clock, the
weather and the week ahead.

```
┌──────────── GitHub Actions (every 5 min) ────────────┐        ┌──── reTerminal E1001 ────┐
│ fetch: Open-Meteo · NWS · iCloud · CTA · ESPN · RSS  │        │ downloads display.bin     │
│ render: Python + Pillow, crisp 1-bit typography      │──────▶ │ (GitHub Pages, encrypted) │
│ pack: pages + glyph atlases + live widgets           │  HTTPS │ draws every page itself   │
│ encrypt: AES-256-GCM with your DISPLAY_KEY           │        │ live: clock, date, scores,│
└──────────────────────────────────────────────────────┘        │ temps, trains, indoor °   │
              ▲ starts a build every 5 min                      └────────────▲─────────────┘
┌─────────────┴──── Cloudflare Worker (worker/) ───────┐   every minute     │
│ live API: scores, game clocks, temperature, trains   │────────────────────┘
└──────────────────────────────────────────────────────┘
```

**Why the split?** Drawing a page takes Python, the fonts and a second or two of
computing, so GitHub Actions does it every 5 minutes. That's fine for the calendar and
news, but not for a clock, a game clock or "train in 3 min". So the server leaves those
spots blank and tells the device what to draw there; the device redraws them every minute
with a flicker-free partial refresh. Numbers that change by the minute come from a small,
free [Cloudflare Worker](worker/) in one request; the Worker also starts the GitHub
build every 5 minutes, because GitHub's own schedule is best effort. The device draws
them with glyphs the server pre-rasterised from the same fonts, so they match the rest
of the page pixel for pixel. The panel does a full (flashing) refresh only once an hour,
to clear ghosting, and sleeps overnight (quiet hours).

**Privacy.** A free GitHub Pages site is public, so the published `display.bin` is
encrypted and authenticated with a key only your display has. Your location, calendar
link and API keys live in repository secrets, never in the code.

## Pages

The three buttons on top: **right** = next page, **left** = previous, **green** =
refresh now and go home. Hold **green for 5 s** to change Wi-Fi. The display returns to
the home page 10 minutes after a button press.

1. **Home**: date and time; temperature, feels-like and precipitation, with a note that looks
   ahead: what to wear in the morning, what's coming during the day ("Snow likely around 3 PM.",
   "Tonight: clear, low of 22°."), and in the evening tonight's weather and what to wear tomorrow;
   status chips; the 7-day forecast; and, when relevant: Ride, Up Next, Muse, trains, your games
   (the score that matters and the next game), Strava, breaking news. When more tiles want in than
   fit, they take turns every 10 minutes, except one that's urgent (a game on, an event within the
   hour). With nothing to show on the right, the clock and weather grow, and the next 24 hours
   (temperature, with feels-like dashed) appear beside the 7 days.
2. **Weather**: current conditions, the 7-day list with temperature ranges, the next 24 hours as a
   curve, and Apple Weather-style tiles: feels like, precipitation, wind, humidity, UV, sunrise/sunset
3. **Briefing**: top stories, Chicago news, and your teams' news
4. **Week**: the week's calendar, your teams' games by day, almanac
5. **Trains**: a live, top-down map of the CTA 'L'. A close-up of your stations (your lines
   bold, hollow where they run underground, the river shaded), a card per station with its next
   trains, and every line in Chicago on the right. Trains are arrows pointing the way they're
   going, moved every minute from the live API (or straight from CTA Train Tracker without one);
   with no fresh positions for 10 minutes they disappear rather than mislead. The map comes from
   City of Chicago open data: rebuild it with `python tools/cta_map_data.py`.

**Always current.** Forecast sentences are worked out for each of the next 18 hours, and
the display switches them on the hour by itself, so a note never talks about a time that
has passed, even if a build is late. Scores show only while they matter: live, starting
soon, or the morning after. All text is at least 15 px.

**At a glance.** A small dot in the top-right corner is filled while the display is online
and turns into a ring when it isn't. A thin bar along the bottom edge counts down to the
next new pages: full when they arrive, shorter each minute, empty when the next are due.
The display learns when builds land and looks for each one as it's due, so new pages show
up within about half a minute. (`device.wifi_dot`, `device.refresh_bar` in config.yaml.)

`python -m kitchen preview` writes PNGs of exactly what the panel will show (set up once with
`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`, then use `.venv/bin/python`).

## Setup

### 1. Secrets

Copy `.env.example` to `.env` for local runs, and add the same values as **repository
secrets** on GitHub (Settings → Secrets and variables → Actions):

| Secret | What |
|---|---|
| `DISPLAY_KEY` | 64 hex chars. `tools/provision.py` creates one in `.env`. Copy it from there. |
| `FIRMWARE_SIGNING_KEY` | Signs firmware updates. `tools/seal_firmware.py --new-key` creates it in `.env` (and the public half in the firmware). |
| `HOME_LAT`, `HOME_LON` | Your home's coordinates (weather, and picking the nearest CTA stations) |
| `ICLOUD_CALENDAR_URL` | Calendar app → right-click a calendar → **Share Calendar… → Public Calendar** → copy the `webcal://` link. Several: separate with commas. |
| `CTA_TRAIN_KEY` | Your CTA Train Tracker API key |
| `CTA_WALK_MINUTES` | Optional: hide trains sooner than your walk to the station |
| `CTA_STATIONS` | Optional: the stations to show, as map ids or names, comma separated (default: the nearest to home) |
| `STRAVA_CLIENT_ID`, `STRAVA_CLIENT_SECRET`, `STRAVA_REFRESH_TOKEN` | Optional, for the Strava tile. Create an app at [strava.com/settings/api](https://www.strava.com/settings/api) with callback domain `localhost`, then run `python tools/strava_auth.py --github`, which fills in all three. |
| `MUSE_FEED_URL`, `MUSE_FEED_TOKEN` | Optional, for the Muse tile: where Muse keeps its status file, and a read-only token. See [docs/MUSE.md](docs/MUSE.md). |
| `LIVE_URL`, `LIVE_TOKEN` | Optional, for minute-by-minute scores and temperatures: your Worker's address, and a random password it shares with the display. See *4. Live data* below. |

The **Ride** tile needs no secrets: it uses calendar events that have a map pin (pick the
place from the suggestions when you add the event's location in Apple Calendar).
Uber and Lyft don't offer ride data to personal projects, so it estimates the drive from
the distance, and its QR code opens Uber (or Lyft, `ride.app` in config.yaml) with the
destination filled in.

### 2. Publish (GitHub Pages)

Push this repository to GitHub, then **Settings → Pages → Source: GitHub Actions**. The
*Render dashboard* workflow runs on every push and on a schedule. Your frame URL is
`https://<user>.github.io/<repo>/display.bin`. Put it in `.env` as `FRAME_URL`.

### 3. Flash the display

Needs [PlatformIO](https://platformio.org/) (`pip install platformio`).

```bash
python tools/provision.py          # writes firmware/include/secrets.h from .env
cd firmware && pio run -t upload   # USB-C; the reTerminal shows up as a CH340 serial port
pio device monitor                 # optional: watch the logs
```

On first boot the display shows Wi-Fi instructions: on your phone, join the
**Kitchen-Display-Setup** network with the password shown on the screen (a new one each
time), and pick your home Wi-Fi.

To test without GitHub: `python -m kitchen serve`, then
`python tools/provision.py --local` and flash. The device then pulls from your computer.

**After this, no more cables.** Every push that changes `firmware/` runs the Firmware
workflow: it builds the firmware, then on a separate, fresh machine signs it with
`FIRMWARE_SIGNING_KEY`, encrypts it with `DISPLAY_KEY`, and publishes it as the `firmware`
release, which each build copies onto the site. The display checks at start-up and every
hour, installs only a newer build with a valid signature, and restarts. If the new firmware
can't draw a frame, the next restart goes back to the old one.

How it stays yours:
- The display only connects out; it runs no server on your network. Its one exception is
  the setup hotspot, which has a fresh password shown only on its screen, and which
  refuses firmware uploads.
- Firmware needs a signature from `FIRMWARE_SIGNING_KEY`. The display holds only the public
  half (`firmware/include/firmware_key.h`), and only the signing job sees the private half,
  so neither the display key (used by every page build) nor the display itself can be used
  to make firmware it will accept. Old builds can't be replayed as new ones.
- Pages and firmware are encrypted, so the public site gives nothing away.
- Make the keys once: `python tools/provision.py` (display key) and
  `python tools/seal_firmware.py --new-key` (signing key; then add both as secrets).

### 4. Live data (optional, free)

A small [Cloudflare Worker](worker/src/index.js) keeps game scores, game clocks, the
temperature and train times current every minute, and starts the GitHub build every
5 minutes. Without it, those update with each build, and builds run only when GitHub's
schedule gets to them. Cloudflare's free plan is plenty: the display makes about 1,440
requests a day.

1. Create a free account at [cloudflare.com](https://dash.cloudflare.com/sign-up), verify
   your email address, and pick a workers.dev subdomain (dashboard → Workers & Pages).
2. In `worker/`: `npm install`, then `npx wrangler login` and `npx wrangler deploy`. It
   prints the Worker's address, `https://kitchen-live.<account>.workers.dev`.
3. Make a random password (`python -c "import secrets; print(secrets.token_hex(24))"`) and
   save it as `npx wrangler secret put LIVE_TOKEN` and as the `LIVE_TOKEN` repository
   secret. Save the address as the `LIVE_URL` repository secret.
4. For the 5-minute builds: GitHub → Settings → Developer settings → Fine-grained tokens →
   *Generate new token*, only this repository, permission **Actions: Read and write**. Save
   it with `npx wrangler secret put GITHUB_TOKEN`. Edit `GITHUB_REPO` in `worker/wrangler.toml`.

The display needs no changes: the next build tells it where the Worker is.

### 5. Public page

Every build also publishes a public view of the display at `https://<user>.github.io/<repo>/`:
the page the display shows right now, framed like the device, with a button for each page
(← → work too). It refreshes every minute.

It's the same build drawn a second time without the personal tiles (calendar, ride, trains,
Strava, Muse, notes) and without the display's indoor temperature; the other tiles take their
space, as they do when a tile has nothing to show. To keep a new module off it, add
`private = True` to its class; to hide a detail, check `ctx.public` in `render()`.

## Customising

Everything is in [`config.yaml`](config.yaml): teams, news feeds, stations, quiet hours,
and the page layouts (nested rows and columns of module slots). After an edit,
`python -m kitchen preview` shows the result. Push, and the display picks it up.

- **Teams**: `sports.teams` uses `league:team` with ESPN abbreviations or ids (`nfl:CHI`, `ncaaf:194`),
  most important first: when there isn't room for every game or story, the first teams win.
- **Stations**: leave `trains.stations` empty for the nearest to home, or list names/map ids.
- **New tiles**: see [docs/MODULES.md](docs/MODULES.md). A module is one Python file in `plugins/`.
  [`plugins/note.py`](plugins/note.py) is a complete example (a note you edit from your phone).

## Repository layout

```
config.yaml                 what's on the screen, and where
requirements.txt            Python packages for the renderer
kitchen/                    renderer: modules, layout, typography, payload
  modules/                  built-in tiles (weather, calendar, cta_trains, sports, news, …)
  render/                   canvas, theme (type scale), icons, layout, glyph atlases
plugins/                    your own modules, auto-loaded
tests/                      end-to-end test incl. a Python port of the device renderer
firmware/                   PlatformIO project for the reTerminal E1001
worker/                     Cloudflare Worker: live scores, temps, trains; starts builds
tools/provision.py          writes the device's secrets.h
tools/backup_flash.sh       backs up the device's original firmware
.github/workflows/          render.yml builds + publishes; test.yml checks every push
```

## Troubleshooting

- **Bottom-right says "Last update 3:12p"**: the device hasn't received a new build for
  90+ minutes. Check the Actions tab, and the Worker's logs (`npx wrangler tail` in `worker/`).
- **"Can't read the dashboard"**: the device's key doesn't match the `DISPLAY_KEY` secret.
  Re-run `tools/provision.py` and flash again.
- **A tile says "Add your … secret"**: that module is missing configuration.
- **Serial logs**: `pio device monitor` (115200 baud) shows Wi-Fi, fetches and refreshes.

## Restoring the original firmware

A backup of the factory SenseCraft firmware was taken before flashing
(`backup/full-flash.bin`, git-ignored). To restore it:

```bash
esptool --chip esp32s3 --port /dev/cu.usbserial-XXXX --baud 115200 write-flash 0 backup/full-flash.bin
```

## Credits

Font: [Inter](https://rsms.me/inter/) (SIL Open Font License), the open typeface closest
to Apple's San Francisco. SF itself can't be used here: its license only covers mock-ups
of software for Apple platforms and doesn't allow redistribution. Data: Open-Meteo, National
Weather Service, CTA Train Tracker, City of Chicago Data Portal, ESPN, and each news
outlet's public RSS feed.
