# Writing a module

A module is a tile on the dashboard: one Python class. Two methods do the work,
kept deliberately separate:

| method | does | may fail? |
|---|---|---|
| `async fetch(ctx)` | network I/O, returns JSON-able data | yes: the last good data is reused for up to `max_stale` seconds |
| `render(c, box, data, ctx)` | draws into its box | no I/O, just drawing |

Two more make it a good citizen of the adaptive layout:

| method | does |
|---|---|
| `visible(data, ctx)` | return `False` when there's nothing worth showing; the tile disappears and its neighbours grow into the space |
| `measure(c, width, data, ctx)` | the content height it would like, as an `int` or a `(minimum, preferred)` pair; used for slots sized `height: auto` |
| `urgent(data, ctx)` | return `True` when it must be seen now (a game on, an event within the hour); it then keeps its place when tiles take turns or space is short |

And a few for modules that build on others or on rate-limited services:

| | does |
|---|---|
| `uses()` | ids of other modules whose data you read as `ctx.peers[id]` (the ride tile reads `calendar` and `weather`) |
| `ctx.memo` (in fetch) | a small dict kept between builds, encrypted, e.g. an OAuth token that rotates |
| `min_interval = 900` | fetch at most every 15 minutes; builds in between reuse the last result |
| `raise SetupNeeded(msg, quiet=True)` | an optional extra that isn't configured stays hidden instead of showing a hint |

## The smallest useful module

```python
# plugins/hello.py
from kitchen import Module, register

@register("hello")
class Hello(Module):
    """Says hello."""

    icon = "house"                      # card header symbol (see render/icons.py)

    class Options(Module.Options):      # validated from config.yaml
        name: str = "world"

    async def fetch(self, ctx):
        return {"greeting": f"Hello, {self.options.name}"}

    def measure(self, c, width, data, ctx):
        return 60                       # header + one line

    def render(self, c, box, data, ctx):
        inner = self.header(c, box, "Hello")                 # icon + title, returns the rest
        c.text(inner.x, inner.y + 20, data["greeting"], "title2")
```

```yaml
# config.yaml
modules:
  hello: {name: Kitchen}
pages:
  - id: home
    layout:
      rows:
        - {module: hello, height: auto}
        - ...
```

Run `python -m kitchen preview` and open `preview/preview-home.png`.
`python -m kitchen modules` lists every module type and its options.

## Look and feel

The dashboard follows Apple's Home app: content on rounded cards, one sans-serif
family, a strict type ramp. The layout draws the card and its padding for you
(`box` is the inside), so tiles line up without trying. Set `card = False` for
things that sit directly on the page, like the clock, or override
`has_card(slot)` to decide per variant.

Text styles live in `kitchen/render/theme.py`, named after Apple's:

| style | use |
|---|---|
| `large_title`, `title1`, `title2`, `title3` | big statements: a lead headline, the date |
| `headline` | card titles, emphasis |
| `body`, `callout`, `callout_strong` | list rows |
| `subhead`, `subhead_strong` | secondary text, chips |
| `footnote`, `footnote_strong`, `caption` | metadata, group labels, badges |
| `temp_hero`, `temp_lg`, `value`, `value_sm`, `num`, `num_strong` | numbers (tabular where it matters) |

Everything is 1-bit: black and white only, no grey. Use weight for hierarchy.
Avoid dithered "grey" behind text.

```python
c.text(x, baseline, "Hi", "body", anchor="ls", max_width=200)   # returns width; ellipsizes
c.measure("Hi", "body"); c.wrap(text, "body", width, max_lines=2)
c.card(box); c.capsule(box); c.hline(x1, x2, y)
c.badge(x, baseline, "LIVE")                                     # black capsule, white text
self.header(c, box, "Title", "right note", icon="tram") -> remaining Box

from kitchen.render import icons, components
icons.weather_icon(c, Box(...), wmo_code, is_day)               # filled, SF Symbols style
icons.symbol(c, Box(...), "calendar")                            # house, tram, calendar, sportscourt,
                                                                  # newspaper, sunrise, sunset, drop,
                                                                  # wind, warning, clock, moon, sun, cloud
components.chip(c, x, y, "4:21 PM", "sunset")                   # Home-app style status capsule
```

## Knowing when to show

Make `visible()` honest and the page sorts itself out. The built-in modules:

- **calendar** shows only if an event is still to come in the slot's window (`days: 2` = today and tomorrow).
- **sports** shows a game only while it matters: live, starting within `soon_hours` (or later today),
  or finished within `final_hours`; the first teams in `teams` win when space is short. On home
  (`variant: teams`) it's at most `rows: 2`: the game that matters now, then the next one today or
  tomorrow. The Week page (`variant: week`) has the rest.
- **cta_trains** hides when no trains are predicted. With two stations, each station's name heads its
  trains; with one, it's in the header.
- **cta_map** (the Trains page) draws the map at build time and leaves the trains to the device:
  `ctx.live.map(...)` sends a projection and marker shapes, and the device places each train
  from the live API's `pos` values every minute. Options: `stations`, `lines` (drawn bold),
  `walk_minutes`, `zoom` (metres per pixel).
- **weather** adds chips only when they matter: wind gusts, poor air, high UV, NWS alerts.
- **news** ticker with `only_breaking: true` appears only for breaking stories (carried by 4+ outlets
  within 90 minutes, or 2+ when a feed marks it breaking); `avoid: [death]` leaves out deaths and violence.
- **ride** appears before a calendar event with a map pin that's too far to walk, until it starts.
- **strava** shows a workout for 16 hours after it ends, and the week's totals Sunday evening and Monday morning.
- **agent** (Muse) shows while something needs you or is in progress.

Urgent now (`urgent()`): calendar, an event under way or within the hour; sports, a game on;
ride, whenever it shows; agent, something needs you.

A layout node can also be shown on a schedule: `when: {hours: "06:00-09:30", days: "mon-fri"}`.

## Fetching

`ctx.http` is a shared `httpx.AsyncClient`. Use the helpers for retries:

```python
from kitchen import fetch, SetupNeeded

async def fetch(self, ctx):
    if not self.options.api_key:
        raise SetupNeeded("Add the FOO_KEY secret.")      # shown as a friendly hint on the tile
    return await fetch.get_json(ctx.http, "https://api.example.com/x", params={"k": self.options.api_key})
```

Also available: `ctx.now` (aware datetime), `ctx.tz`, `ctx.location` (`latitude`,
`longitude`), `ctx.app` (the whole config). Return plain JSON types; the result is
cached between runs, encrypted. A tile whose fetch fails with nothing cached is
hidden rather than showing an error.

Secrets go in `config.yaml` as `${ENV_VAR}` and in GitHub repository secrets. Also add
them to the `env:` block of `.github/workflows/render.yml`.

Per-slot options from the layout (anything that isn't a layout key) arrive in
`ctx.slot`. That's how one module offers several looks: `{module: weather, variant: week}`.

## Layout

Pages are trees of `rows` and `columns` (full reference at the top of
`kitchen/render/layout.py`):

- **Sizes:** `240` (px), `2fr` (a share of what's left), or `auto` (the module's own `measure()`).
- **`grow: 1`:** leftover space goes to this child; otherwise the last child stretches, so edges line up.
- **`priority`:** when space is short, `auto` tiles with lower priority shrink first, and if their
  minimums still don't fit, they're left out, lowest priority first. Only tiles that have a
  `priority` can be left out; give one to anything optional.
- **`wrap_below: 560`** on a columns node stacks it as rows when it's narrower than that. The home
  page uses this to put the clock and the weather side by side once the right column disappears.
- **`card: false`:** draw the slot directly on the page.
- **`rotate: 10`** on a rows node: when its tiles with a priority (0 or more) don't all fit, they take
  turns, and every 10 minutes the next one is sure of a place. Urgent tiles keep theirs.
  **`most: 3`** shows at most that many tiles with a priority, even with room for more.
- **`extra: true`:** a filler that shows only when the other tiles have all they want and there's
  still room. It never pushes a tile out, and it doesn't keep its column on the page by itself.
  The home page fills spare room with the next 24 hours.

## Live widgets (drawn by the device)

Anything that must stay current between builds is drawn by the device. Leave the area
blank and register a widget instead:

```python
# re-evaluated every minute on the device
ctx.live.text(Box(x, y, w, h), baseline, "title3", "{dddd}, {mmmm} {d}")
ctx.live.text(Box(...), baseline, "subhead_strong", "{in_temp}  {in_rh}")

# minutes until each time; the device keeps it fresh from a live provider if given
ctx.live.countdown(Box(...), baseline, [epoch1, epoch2], style="value", rest_style="subhead_strong",
                   unit_style="footnote", sep=", ", align="right",
                   source={"p": "cta", "m": map_id, "s": stop_id, "r": route})

# text that changes on schedule, so the screen stays right between builds: the device
# shows the last step that has started (weather.py works out a sentence for each coming hour)
ctx.live.text(Box(...), baseline, "callout", "Snow likely around 3 PM.",
              steps=[(epoch_now, "Snow likely around 3 PM."), (epoch_3pm, "Snow ending around 6 PM.")])

# frames shown in turn (e.g. rotating headlines), one per `every` seconds
ctx.live.cycle(box, [img1, img2, img3], every=60)

# a value the live API (worker/) keeps current: {$} is the build's value until the
# device has a fresher one. Leave room for it to change (the box is the limit; a value
# that doesn't fit falls back to the build's).
ctx.live.feed({"wx": {"lat": lat, "lon": lon, "unit": "F"}})   # ask the Worker for it
ctx.live.text(Box(...), baseline, "subhead", "Feels like {$}", source="wx:feels", value="26°")
# strong/not strong: a leading score in bold, a game in progress in a black capsule
ctx.live.text(Box(...), baseline, "caption", "{$}", source=f"g:{game_id}:status", value="8:48 3rd",
              alt_style="subhead", pill=8, align="right")
```

A new kind of live value means adding it to the Worker (`worker/src/index.js`), which is
just JavaScript: no firmware change, no reflash.

Template tokens: `{h} {hh} {H} {HH} {mm} {ampm} {ap} {dddd} {ddd} {mmmm} {mmm} {d} {dd}
{yyyy} {in_temp} {in_rh} {batt} {stale}`. The server rasterises exactly the glyphs these
can produce, in the requested style.

Adding a new widget *type* or live *provider* means touching the firmware too
(`firmware/src/render.cpp`, `firmware/src/net.cpp`) and its Python twin in
`kitchen/live.py`. `tests/test_pipeline.py` checks that the twins agree
pixel for pixel.
