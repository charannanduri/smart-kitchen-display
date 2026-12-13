# Writing a module

A module is a tile on the dashboard. It's one Python class with two methods, kept
deliberately separate:

| method | does | may fail? |
|---|---|---|
| `async fetch(ctx)` | network I/O, returns JSON-able data | yes: the last good data is reused for up to `max_stale` seconds |
| `render(c, box, data, ctx)` | draws into its box | no I/O, just drawing |

## The smallest useful module

```python
# plugins/hello.py
from kitchen import Module, register

@register("hello")
class Hello(Module):
    """Says hello."""

    class Options(Module.Options):      # validated from config.yaml
        name: str = "world"

    async def fetch(self, ctx):
        return {"greeting": f"Hello, {self.options.name}"}

    def render(self, c, box, data, ctx):
        inner = self.header(c, box, "Hello")              # small-caps section label
        c.text(inner.x, inner.y + 30, data["greeting"], "title")
```

```yaml
# config.yaml
modules:
  hello: {name: Kitchen}
pages:
  - id: home
    layout:
      rows:
        - {module: hello, height: 80}
        - ...
```

Run `cd server && python -m kitchen preview` and open `preview/preview-home.png`.
`python -m kitchen modules` lists every module type and its options.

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
cached between runs, encrypted.

Secrets go in `config.yaml` as `${ENV_VAR}` and in GitHub repository secrets. Also add
them to the `env:` block of `.github/workflows/render.yml`.

## Drawing

`c` is a `Canvas` (see `server/kitchen/render/canvas.py`); `box` is your `Box(x, y, w, h)`.

```python
c.text(x, baseline, "Hi", "body", anchor="ls", max_width=200)   # returns width; ellipsizes
c.measure("Hi", "body"); c.wrap(text, "body", width, max_lines=2)
c.hline(x1, x2, y); c.vline(x, y1, y2); c.dotted_hline(x1, x2, y)
c.rect(box); c.rounded(box, radius); c.pattern(box, 0.25)        # dithered "grey"
c.badge(x, baseline, "LIVE")                                     # inverted pill
icons.weather_icon(c, Box(...), wmo_code, is_day)                # kitchen.render.icons
self.header(c, box, "Title", "right note") -> remaining Box
```

Text styles are named, so the whole look lives in `server/kitchen/render/theme.py`:
`clock, display, display_sm, headline, title, date, italic, italic_sm` (serif) and
`label, label_lg, badge, body, body_strong, body_lg, small, small_strong, num, num_strong,
num_lg, num_xl` (sans). Everything is 1-bit: there is no grey, only black, white and
dither patterns. Text 14 px and up reads well across a kitchen.

Per-slot options from the layout arrive in `ctx.slot`. That's how one module offers
several looks: `{module: weather, variant: week}`.

## Live widgets (drawn by the device)

Anything that must stay current between builds is drawn by the device. Leave the area
blank and register a widget instead:

```python
# re-evaluated every minute on the device
ctx.live.text(Box(x, y, w, h), baseline, "title", "{h}:{mm}")
ctx.live.text(Box(...), baseline, "small", "Inside {in_temp} · {in_rh}")

# minutes until each time; the device keeps it fresh from a live provider if given
ctx.live.countdown(Box(...), baseline, [epoch1, epoch2], style="num_lg", rest_style="num",
                   unit_style="small", source={"p": "cta", "m": map_id, "s": stop_id, "r": route})

# frames shown in turn (e.g. rotating headlines), one per `every` seconds
ctx.live.cycle(box, [img1, img2, img3], every=60)
```

Template tokens: `{h} {hh} {H} {HH} {mm} {ampm} {ap} {dddd} {ddd} {mmmm} {mmm} {d} {dd}
{yyyy} {in_temp} {in_rh} {batt} {stale}`. The server rasterises exactly the glyphs these
can produce, in the requested style.

Adding a new widget *type* or live *provider* means touching the firmware too
(`firmware/src/render.cpp`, `firmware/src/net.cpp`) and its Python twin in
`server/kitchen/live.py`. `server/tests/test_pipeline.py` checks that the twins agree
pixel for pixel.
