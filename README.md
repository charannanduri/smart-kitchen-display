# Kitchen Display

A kitchen dashboard for the **Seeed reTerminal E1001** (7.5" 800×480 black-and-white
e-paper, ESP32-S3), styled after Apple's Home app: the time, weather for today and the
week, your iCloud appointments, live CTA train countdowns, your teams' games,
headlines with breaking-news detection, and an almanac. It's built so adding a new
tile is one small Python file.

**It shows what matters right now.** Tiles appear only when they have something to
say: the calendar when you have plans, your teams on game days, trains when trains
are running, a wind or air-quality chip when it's notable, a black banner for
breaking news or a weather warning. Everything else grows into the space. On a quiet
evening the page is just a big clock, the weather and the week ahead.

```
┌──────────── GitHub Actions (every ~5 min) ───────────┐        ┌──── reTerminal E1001 ────┐
│ fetch: Open-Meteo · NWS · iCloud · CTA · ESPN · RSS  │        │ downloads display.bin     │
│ render: Python + Pillow, crisp 1-bit typography      │──────▶ │ (GitHub Pages, encrypted) │
│ pack: pages + glyph atlases + live widgets           │  HTTPS │ draws every page itself   │
│ encrypt: AES-256-GCM with your DISPLAY_KEY           │        │ live: clock, date, CTA,   │
└──────────────────────────────────────────────────────┘        │ indoor temp, ticker       │
                                                                └──────────────────────────┘
```

**Why the split?** GitHub only rebuilds every 5–15 minutes, which is fine for weather and
news but not for a clock or "train in 3 min". So the server leaves those spots blank and
tells the device what to draw there; the device redraws them every minute with a
flicker-free partial refresh (it polls CTA Train Tracker itself). It draws them with
glyphs the server pre-rasterised from the same fonts, so they match the rest of the page
pixel for pixel. The panel does a full (flashing) refresh only once an hour, to clear
ghosting, and sleeps overnight (quiet hours).

**Privacy.** A free GitHub Pages site is public, so the published `display.bin` is
encrypted and authenticated with a key only your display has. Your location, calendar
link and API keys live in repository secrets, never in the code.

## Pages

The three buttons on top: **right** = next page, **left** = previous, **green** =
refresh now and go home. Hold **green for 5 s** to change Wi-Fi. The display returns to
the home page 10 minutes after a button press.

1. **Home**: date and time, current weather with a plain-language outlook ("Rain likely around 3 PM."),
   status chips, the 7-day forecast, Up Next, trains and your games, and a rotating headline
2. **Briefing**: top stories, Chicago news, sports headlines
3. **Week**: the hourly forecast, the week's calendar, today's games league by league, almanac

`python -m kitchen preview` writes PNGs of exactly what the panel will show.

## Setup

### 1. Secrets

Copy `.env.example` to `.env` for local runs, and add the same values as **repository
secrets** on GitHub (Settings → Secrets and variables → Actions):

| Secret | What |
|---|---|
| `DISPLAY_KEY` | 64 hex chars. `tools/provision.py` creates one in `.env`. Copy it from there. |
| `HOME_LAT`, `HOME_LON` | Your home's coordinates (weather, and picking the nearest CTA stations) |
| `ICLOUD_CALENDAR_URL` | Calendar app → right-click a calendar → **Share Calendar… → Public Calendar** → copy the `webcal://` link. Several: separate with commas. |
| `CTA_TRAIN_KEY` | Your CTA Train Tracker API key |
| `CTA_WALK_MINUTES` | Optional: hide trains sooner than your walk to the station |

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
**Kitchen-Display-Setup** network and pick your home Wi-Fi.

To test without GitHub: `cd server && python -m kitchen serve`, then
`python tools/provision.py --local` and flash. The device then pulls from your computer.

## Customising

Everything is in [`config.yaml`](config.yaml): teams, news feeds, stations, quiet hours,
and the page layouts (nested rows and columns of module slots). After an edit,
`cd server && python -m kitchen preview` shows the result. Push, and the display picks it up.

- **Teams**: `sports.teams` uses `league:team` with ESPN abbreviations or ids (`nfl:CHI`, `ncaaf:194`).
- **Stations**: leave `trains.stations` empty for the nearest to home, or list names/map ids.
- **New tiles**: see [docs/MODULES.md](docs/MODULES.md). A module is one Python file in `plugins/`.
  [`plugins/note.py`](plugins/note.py) is a complete example (a note you edit from your phone).

## Repository layout

```
config.yaml                 what's on the screen, and where
server/kitchen/             renderer: modules, layout, typography, payload
  modules/                  built-in tiles (weather, calendar, cta_trains, sports, news, …)
  render/                   canvas, theme (type scale), icons, layout, glyph atlases
server/tests/               end-to-end test incl. a Python port of the device renderer
plugins/                    your own modules, auto-loaded
firmware/                   PlatformIO project for the reTerminal E1001
tools/provision.py          writes the device's secrets.h
tools/backup_flash.sh       backs up the device's original firmware
.github/workflows/render.yml  build + publish every ~5 minutes
```

## Troubleshooting

- **Bottom-right says "Last update 3:12p"**: the device hasn't received a new build for
  90+ minutes. Check the Actions tab, and that the schedule hasn't been disabled.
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
