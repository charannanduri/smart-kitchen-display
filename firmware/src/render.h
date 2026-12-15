// Framebuffer compositing and live widgets. Mirrors kitchen/live.py and
// kitchen/render/atlas.py so device output matches the server preview.
#pragma once
#include <Arduino.h>
#include <functional>
#include <time.h>

#include "config.h"
#include "payload.h"

struct LiveContext {
  time_t now = 0;
  bool fahrenheit = true;
  bool haveClimate = false;
  float tempC = 0, rh = 0;
  int batteryPct = -1;
  uint32_t generated = 0;
  bool online = false;              // Wi-Fi up and the last look for new pages answered (dot)
  time_t barStart = 0, barEnd = 0;  // new pages arrived .. the next are due (bar)
  // returns fresh live times for a widget source, or nullptr to use the payload's own
  std::function<const std::vector<uint32_t>*(const String& provider, const String& key)> lookup;
  // returns a fresh value from the live API, or nullptr to use the payload's own
  std::function<const LiveValue*(const String& key)> value;
  // returns fresh train positions (and when they were fetched), or nullptr: the payload's own
  std::function<const std::vector<TrainPos>*(uint32_t& stamp)> positions;
};

class Framebuffer {
 public:
  bool begin();
  uint8_t* data() { return buf_; }
  void loadPage(const uint8_t* img, size_t len);
  void fill(int x, int y, int w, int h, bool black);
  void blit(int x, int y, const uint8_t* bits, int w, int h, bool black);  // set bits only
  void copy(int x, int y, const uint8_t* bits, int w, int h);              // opaque
  void set(int x, int y, bool black) {
    if (x < 0 || y < 0 || x >= EPD_W || y >= EPD_H) return;
    uint8_t* b = buf_ + y * FB_STRIDE + (x >> 3);
    if (black) *b |= 0x80 >> (x & 7);
    else *b &= ~(0x80 >> (x & 7));
  }
  int drawText(const Font& f, const uint8_t* blob, int x, int baseline, const char* utf8, bool black);
  static int measure(const Font& f, const char* utf8);

 private:
  uint8_t* buf_ = nullptr;  // 1 = black, MSB first, 100 bytes per row
};

String expandTemplate(const char* tpl, const LiveContext& ctx, const char* value = "");

// Draws the widget if its content changed (or `force`). Returns true if pixels changed.
bool renderWidget(Framebuffer& fb, const Payload& p, Widget& w, const LiveContext& ctx, bool force);
