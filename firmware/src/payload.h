// The server's build: pages (bitmaps), glyph atlases and live widgets.
// Format is documented in server/kitchen/payload.py.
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

enum class WidgetType : uint8_t { Text, Countdown, Cycle };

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
  // CTA Train Tracker (device-side live polling)
  String ctaKey;
  std::vector<String> ctaMapIds;
  uint32_t ctaPollSeconds = 60;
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
