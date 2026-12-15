// The server's build: pages (bitmaps), glyph atlases and live widgets.
// Format is documented in kitchen/payload.py.
#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>
#include <vector>

struct Glyph {
  uint32_t cp;
  int16_t adv, x0, y0;
  uint16_t w, h;
  uint32_t off;
};

struct Font {
  const char* name = "";
  int16_t asc = 0, desc = 0;
  bool upper = false;
  std::vector<Glyph> glyphs;  // sorted by code point
  const Glyph* find(uint32_t cp) const;
};

enum class WidgetType : uint8_t { Text, Countdown, Cycle, Map, Dot, Bar };

// A train on a map: where it is (1e-5 degrees), which way it's heading (degrees,
// 0 = north, clockwise) and on which line (an index into ROUTES).
struct TrainPos {
  int32_t lat, lon;
  int16_t heading;
  int8_t route;
};

// Train Tracker route codes, in the order of ROUTES in kitchen/live.py.
constexpr int ROUTE_COUNT = 8;
extern const char* const ROUTES[ROUTE_COUNT];
int routeIndex(const char* code);  // "Blue" or "blue" -> 1; -1 if unknown

constexpr uint32_t POS_MAX_AGE_S = 600;  // older train positions aren't drawn (POS_MAX_AGE)

struct MapRoute {     // a line whose trains a map shows, in drawing order
  int8_t route;
  const char* label;  // on the marker ("B"), or ""
  int16_t dx, dy;     // label pen offset from the train's pixel
};

struct MapOverlay {   // pixels put back from the map after the trains (names stay on top)
  int16_t x, y, w, h;
  uint32_t off;       // 1-bit mask in the blob
};

// A value from the live API (worker/): a score, a game clock, a temperature.
struct LiveValue {
  String text;
  bool strong = true;  // leading score / game in progress / any weather value
};

struct Widget {
  WidgetType type;
  int16_t x, y, w, h, baseline = 0;
  char align = 'l';
  bool invert = false;
  // text
  const Font* font = nullptr;
  const char* tpl = "";
  std::vector<std::pair<uint32_t, const char*>> steps;  // timed text: from (epoch), template
  const char* value = "";  // {$} until the device has a fresh live value (the build's)
  bool strong = true;      // ...and whether that one is strong
  uint8_t pill = 0;        // > 0: strong values sit in a black capsule (side padding)
  int8_t altDy = 0;        // baseline shift when drawn in font2 (values that aren't strong)
  // countdown
  const Font* font2 = nullptr;
  const Font* fontUnit = nullptr;
  std::vector<uint32_t> times;
  int maxItems = 3, minMinutes = 0;
  const char *sep = "  ", *unit = " min", *due = "Due", *empty = "-";
  String srcProvider, srcKey;  // e.g. "cta", "30074|Brn"
  // cycle
  std::vector<std::pair<uint32_t, uint32_t>> frames;  // [offset, length] into blob
  uint32_t every = 60;
  // map: a picture without trains, and markers drawn on it (see kitchen/live.py LiveMap)
  uint32_t bgOff = 0;                          // the picture, w x h, 1-bit
  int16_t clipX = 0, clipY = 0, clipW = 0, clipH = 0, clipR = 0;  // markers stay inside
  int32_t lat0 = 0, lon0 = 0, sx = 0, sy = 0;  // projection, see projectPos()
  uint16_t mkW = 0, mkH = 0, mkAx = 0, mkAy = 0;
  uint32_t mkOff = 0;                          // 16 headings x (halo plane, ink plane)
  std::vector<MapRoute> routes;
  std::vector<MapOverlay> overlays;
  std::vector<TrainPos> positions;             // the build's
  uint32_t seen = 0;                           // ...observed at
  // dot (connection status): the ring's thickness when offline
  uint8_t lw = 2;
  // runtime: what is currently drawn, so we only refresh on change
  String drawn;
};

struct Page {
  const char* id = "";
  uint32_t imgOff = 0, imgLen = 0;
  std::vector<Widget> widgets;
};

struct Settings {
  uint32_t generated = 0;
  String tz;
  bool fahrenheit = true;
  uint32_t checkSeconds = 300;
  uint32_t fullRefreshMinutes = 60;
  int quietStart = -1, quietEnd = -1;  // minutes since midnight
  uint32_t pageTimeoutSeconds = 600;
  bool battery = false;
  uint32_t wakeMinutes = 30;
  String firmwareUrl;  // over-the-air updates (firmware.yml): firmware.ver and firmware.bin live here
  // CTA Train Tracker (device-side live polling)
  String ctaKey;
  std::vector<String> ctaMapIds;
  uint32_t ctaPollSeconds = 60;
  // CTA Train Tracker positions for maps (device-side polling, without a live API)
  String posKey, posRoutes;  // routes comma separated, e.g. "Red,Blue,G"
  uint32_t posPollSeconds = 60;
  // Live API (worker/): scores, temperatures and trains in one request
  String liveUrl, liveToken, liveBody;
  uint32_t livePollSeconds = 60;
};

class Payload {
 public:
  ~Payload();
  // Takes ownership of `data` (heap_caps_malloc'd). Returns false + message on failure.
  bool load(uint8_t* data, size_t len, const uint8_t key[32], String& err);

  Settings settings;
  std::vector<Font> fonts;
  std::vector<Page> pages;
  const uint8_t* blob = nullptr;
  size_t blobLen = 0;

  const Font* font(const char* name) const;

 private:
  uint8_t* plain_ = nullptr;
  JsonDocument* doc_ = nullptr;
};

bool decryptPayload(const uint8_t* in, size_t len, const uint8_t key[32], uint8_t** out, size_t* outLen, String& err);
