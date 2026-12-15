#include "render.h"

#include <algorithm>
#include <math.h>
#include <esp_heap_caps.h>
#include <vector>

namespace {

const char* DAYS[] = {"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"};
const char* MONTHS[] = {"January", "February", "March",     "April",   "May",      "June",
                        "July",    "August",   "September", "October", "November", "December"};

// Decode one UTF-8 code point and advance the pointer.
uint32_t nextCodepoint(const char*& s) {
  const uint8_t* p = (const uint8_t*)s;
  uint32_t cp;
  int extra;
  if (p[0] < 0x80) { cp = p[0]; extra = 0; }
  else if ((p[0] & 0xE0) == 0xC0) { cp = p[0] & 0x1F; extra = 1; }
  else if ((p[0] & 0xF0) == 0xE0) { cp = p[0] & 0x0F; extra = 2; }
  else { cp = p[0] & 0x07; extra = 3; }
  s++;
  for (int i = 0; i < extra && *s; i++, s++) cp = (cp << 6) | ((uint8_t)*s & 0x3F);
  return cp;
}

const Glyph* glyphFor(const Font& f, uint32_t cp) {
  if (f.upper && cp >= 'a' && cp <= 'z') cp -= 32;
  const Glyph* g = f.find(cp);
  return g ? g : f.find('?');
}

String two(int v) {
  char b[4];
  snprintf(b, sizeof b, "%02d", v);
  return b;
}

String hmShort(time_t t) {
  struct tm tm;
  localtime_r(&t, &tm);
  int h = tm.tm_hour % 12 ? tm.tm_hour % 12 : 12;
  return String(h) + ":" + two(tm.tm_min) + (tm.tm_hour < 12 ? "a" : "p");
}

}  // namespace

// ------------------------------------------------------------------ framebuffer
bool Framebuffer::begin() {
  buf_ = (uint8_t*)heap_caps_malloc(FB_SIZE, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  if (!buf_) buf_ = (uint8_t*)heap_caps_malloc(FB_SIZE, MALLOC_CAP_8BIT);
  if (buf_) memset(buf_, 0, FB_SIZE);
  return buf_ != nullptr;
}

void Framebuffer::loadPage(const uint8_t* img, size_t len) {
  memcpy(buf_, img, std::min<size_t>(len, FB_SIZE));
}

void Framebuffer::fill(int x, int y, int w, int h, bool black) {
  int x0 = std::max(0, x), y0 = std::max(0, y), x1 = std::min(EPD_W, x + w), y1 = std::min(EPD_H, y + h);
  for (int yy = y0; yy < y1; yy++) {
    uint8_t* row = buf_ + yy * FB_STRIDE;
    for (int xx = x0; xx < x1; xx++) {
      if (black) row[xx >> 3] |= (0x80 >> (xx & 7));
      else row[xx >> 3] &= ~(0x80 >> (xx & 7));
    }
  }
}

void Framebuffer::blit(int x, int y, const uint8_t* bits, int w, int h, bool black) {
  int stride = (w + 7) / 8;
  for (int r = 0; r < h; r++) {
    int yy = y + r;
    if (yy < 0 || yy >= EPD_H) continue;
    uint8_t* row = buf_ + yy * FB_STRIDE;
    const uint8_t* src = bits + r * stride;
    for (int c = 0; c < w; c++) {
      if (!(src[c >> 3] & (0x80 >> (c & 7)))) continue;
      int xx = x + c;
      if (xx < 0 || xx >= EPD_W) continue;
      if (black) row[xx >> 3] |= (0x80 >> (xx & 7));
      else row[xx >> 3] &= ~(0x80 >> (xx & 7));
    }
  }
}

void Framebuffer::copy(int x, int y, const uint8_t* bits, int w, int h) {
  fill(x, y, w, h, false);
  blit(x, y, bits, w, h, true);
}

int Framebuffer::measure(const Font& f, const char* s) {
  int w = 0;
  while (*s) {
    const Glyph* g = glyphFor(f, nextCodepoint(s));
    if (g) w += g->adv;
  }
  return w;
}

int Framebuffer::drawText(const Font& f, const uint8_t* blob, int x, int baseline, const char* s, bool black) {
  int pen = x;
  while (*s) {
    const Glyph* g = glyphFor(f, nextCodepoint(s));
    if (!g) continue;
    if (g->w && g->h) blit(pen + g->x0, baseline + g->y0, blob + g->off, g->w, g->h, black);
    pen += g->adv;
  }
  return pen - x;
}

// ------------------------------------------------------------------ templates
String expandTemplate(const char* tpl, const LiveContext& ctx, const char* value) {
  struct tm tm;
  localtime_r(&ctx.now, &tm);
  int h12 = tm.tm_hour % 12 ? tm.tm_hour % 12 : 12;
  String out;
  for (const char* p = tpl; *p;) {
    if (*p != '{') { out += *p++; continue; }
    const char* e = strchr(p, '}');
    if (!e) { out += p; break; }
    String tok(p + 1, e - p - 1);
    p = e + 1;
    if (tok == "$") out += value;  // the widget's live value
    else if (tok == "h") out += h12;
    else if (tok == "hh") out += two(h12);
    else if (tok == "H") out += tm.tm_hour;
    else if (tok == "HH") out += two(tm.tm_hour);
    else if (tok == "mm") out += two(tm.tm_min);
    else if (tok == "ampm") out += tm.tm_hour < 12 ? "AM" : "PM";
    else if (tok == "ap") out += tm.tm_hour < 12 ? "a" : "p";
    else if (tok == "dddd") out += DAYS[tm.tm_wday];
    else if (tok == "ddd") out += String(DAYS[tm.tm_wday]).substring(0, 3);
    else if (tok == "mmmm") out += MONTHS[tm.tm_mon];
    else if (tok == "mmm") out += String(MONTHS[tm.tm_mon]).substring(0, 3);
    else if (tok == "d") out += tm.tm_mday;
    else if (tok == "dd") out += two(tm.tm_mday);
    else if (tok == "yyyy") out += tm.tm_year + 1900;
    else if (tok == "in_temp") {
      if (ctx.haveClimate) out += String((int)lroundf(ctx.fahrenheit ? ctx.tempC * 9 / 5 + 32 : ctx.tempC)) + "\xC2\xB0";
      else out += "\xE2\x80\x93";  // en dash
    } else if (tok == "in_rh") {
      if (ctx.haveClimate) out += String((int)lroundf(ctx.rh)) + "%";
      else out += "\xE2\x80\x93";
    } else if (tok == "batt") {
      if (ctx.batteryPct >= 0) out += String(ctx.batteryPct) + "%";
      else out += "\xE2\x80\x93";
    } else if (tok == "stale") {
      if (ctx.generated && ctx.now > (time_t)ctx.generated + (time_t)STALE_AFTER_S)
        out += "Last update " + hmShort(ctx.generated);
    }
  }
  return out;
}

// ------------------------------------------------------------------ widgets
namespace {

struct Seg {
  const Font* font;
  String text;
};

// Twin of countdown_segments() in kitchen/live.py
std::vector<Seg> countdownSegments(const Widget& w, const std::vector<uint32_t>& times, time_t now) {
  std::vector<long> mins;
  for (uint32_t t : times) {
    long d = (long)t - (long)now;
    if (d > -30) {
      long m = d >= 0 ? d / 60 : -1;  // floor division
      if (m >= w.minMinutes) mins.push_back(m);
    }
  }
  std::sort(mins.begin(), mins.end());
  if ((int)mins.size() > w.maxItems) mins.resize(w.maxItems);
  std::vector<Seg> segs;
  if (mins.empty()) {
    segs.push_back({w.font, w.empty});
    return segs;
  }
  for (size_t i = 0; i < mins.size(); i++) {
    const Font* f = i == 0 ? w.font : w.font2;
    if (i) segs.push_back({f, w.sep});
    segs.push_back({f, mins[i] <= 0 ? String(w.due) : String(mins[i])});
  }
  if (!(mins.size() == 1 && mins[0] <= 0)) segs.push_back({w.fontUnit, w.unit});
  return segs;
}

// Twin of text_layout() in kitchen/live.py: a fresh live value if there is one
// and it fits the box, otherwise the build's value.
struct TextLayout {
  String text;
  const Font* font;
  int pill, width;
};

TextLayout textLayout(const Widget& w, const LiveContext& ctx) {
  const LiveValue* fresh = nullptr;
  if (w.srcProvider.length() && ctx.value) fresh = ctx.value(w.srcKey);
  const char* tpl = w.tpl;  // timed text: the last step that has started
  for (auto& s : w.steps)
    if ((time_t)s.first <= ctx.now) tpl = s.second;
  TextLayout L;
  for (int k = fresh ? 0 : 1; k < 2; k++) {
    const char* val = k == 0 ? fresh->text.c_str() : w.value;
    bool strong = k == 0 ? fresh->strong : w.strong;
    L.text = expandTemplate(tpl, ctx, val);
    L.font = strong || !w.font2 ? w.font : w.font2;
    L.pill = strong ? w.pill : 0;
    L.width = Framebuffer::measure(*L.font, L.text.c_str()) + 2 * L.pill;
    if (L.width <= w.w) break;
  }
  return L;
}

int isqrt(int v) {
  int r = (int)sqrtf((float)v);
  while (r > 0 && r * r > v) r--;
  while ((r + 1) * (r + 1) <= v) r++;
  return r;
}

// Twin of capsule_insets() in live.py: how far row j of an h-pixel capsule is inset.
int capsuleInset(int h, int j) {
  int d = 2 * j + 1 - h;
  return (h - isqrt(h * h - d * d)) / 2;
}

int alignX(const Widget& w, int width) {
  if (w.align == 'c') return w.x + (w.w - width) / 2;
  if (w.align == 'r') return w.x + w.w - width;
  return w.x;
}

// ------------------------------------------------------------------ train maps
// Twins of heading_index(), project() and clip_span() in kitchen/live.py.
int headingIndex(int deg) {
  deg %= 360;
  if (deg < 0) deg += 360;
  return (deg * 16 + 180) / 360 % 16;
}

void projectPos(const Widget& w, int32_t lat, int32_t lon, int& x, int& y) {
  // integer maths (>> floors, as in Python), so the server's preview lands on the same pixel
  x = w.x + (int)(((int64_t)(lon - w.lon0) * w.sx + 32768) >> 16);
  y = w.y + (int)(((int64_t)(w.lat0 - lat) * w.sy + 32768) >> 16);
}

bool clipSpan(const Widget& w, int y, int& x0, int& x1) {
  int j = y - w.clipY;
  if (j < 0 || j >= w.clipH) return false;
  int k = std::min(j, w.clipH - 1 - j), inset = 0;
  if (k < w.clipR) {
    int t = 2 * w.clipR - 2 * k - 1;
    inset = w.clipR - isqrt(4 * w.clipR * w.clipR - t * t) / 2;
  }
  x0 = w.clipX + inset;
  x1 = w.clipX + w.clipW - inset;
  return true;
}

// Set (black) or clear the pixels of a 1-bit plane, within the map's clip.
void planeClipped(Framebuffer& fb, const Widget& w, const uint8_t* bits, int x, int y, int pw, int ph, bool black) {
  int stride = (pw + 7) / 8;
  for (int r = 0; r < ph; r++) {
    int x0, x1;
    if (!clipSpan(w, y + r, x0, x1)) continue;
    const uint8_t* row = bits + r * stride;
    for (int c = 0; c < pw; c++) {
      int xx = x + c;
      if (xx >= x0 && xx < x1 && (row[c >> 3] & (0x80 >> (c & 7)))) fb.set(xx, y + r, black);
    }
  }
}

// Twin of draw_map() in kitchen/live.py: the map, the trains (route by route, each
// in the order received), then the names put back on top.
void renderMap(Framebuffer& fb, const Payload& p, const Widget& w, const std::vector<TrainPos>* pos) {
  const uint8_t* bg = p.blob + w.bgOff;
  fb.copy(w.x, w.y, bg, w.w, w.h);
  if (pos && w.mkW) {
    int plane = w.mkH * ((w.mkW + 7) / 8);
    for (auto& rt : w.routes) {
      for (auto& t : *pos) {
        if (t.route != rt.route) continue;
        int x, y;
        projectPos(w, t.lat, t.lon, x, y);
        int sx = x - w.mkAx, sy = y - w.mkAy;
        if (sx >= w.clipX + w.clipW || sy >= w.clipY + w.clipH || sx + w.mkW <= w.clipX || sy + w.mkH <= w.clipY)
          continue;
        const uint8_t* sprite = p.blob + w.mkOff + 2 * plane * headingIndex(t.heading);
        planeClipped(fb, w, sprite, sx, sy, w.mkW, w.mkH, false);         // halo: white
        planeClipped(fb, w, sprite + plane, sx, sy, w.mkW, w.mkH, true);  // marker: black
        if (*rt.label && w.font) {                                        // its letter: white
          int pen = x + rt.dx;
          for (const char* s = rt.label; *s;) {
            const Glyph* g = glyphFor(*w.font, nextCodepoint(s));
            if (!g) continue;
            if (g->w && g->h) planeClipped(fb, w, p.blob + g->off, pen + g->x0, y + rt.dy + g->y0, g->w, g->h, false);
            pen += g->adv;
          }
        }
      }
    }
  }
  int bgStride = (w.w + 7) / 8;
  for (auto& o : w.overlays) {
    const uint8_t* m = p.blob + o.off;
    int ms = (o.w + 7) / 8;
    for (int r = 0; r < o.h; r++) {
      for (int c = 0; c < o.w; c++) {
        if (!(m[r * ms + (c >> 3)] & (0x80 >> (c & 7)))) continue;
        int bx = o.x + c - w.x, by = o.y + r - w.y;
        fb.set(o.x + c, o.y + r, bg[by * bgStride + (bx >> 3)] & (0x80 >> (bx & 7)));
      }
    }
  }
}

}  // namespace

bool renderWidget(Framebuffer& fb, const Payload& p, Widget& w, const LiveContext& ctx, bool force) {
  bool ink = !w.invert;
  if (w.type == WidgetType::Text) {
    TextLayout L = textLayout(w, ctx);
    String key = L.text + (L.font == w.font ? "\x01" : "\x02") + String(L.pill);
    if (!force && key == w.drawn) return false;
    fb.fill(w.x, w.y, w.w, w.h, w.invert);
    int x = alignX(w, L.width);
    if (L.pill) {  // a black capsule with knocked-out text (a game in progress)
      for (int j = 0; j < w.h; j++) {
        int in = capsuleInset(w.h, j);
        fb.fill(x + in, w.y + j, L.width - 2 * in, 1, ink);
      }
      fb.drawText(*L.font, p.blob, x + L.pill, w.baseline, L.text.c_str(), !ink);
    } else {
      fb.drawText(*L.font, p.blob, x, w.baseline + (L.font == w.font ? 0 : w.altDy), L.text.c_str(), ink);
    }
    w.drawn = key;
    return true;
  }
  if (w.type == WidgetType::Countdown) {
    const std::vector<uint32_t>* times = &w.times;
    if (ctx.lookup && w.srcProvider.length()) {
      const std::vector<uint32_t>* fresh = ctx.lookup(w.srcProvider, w.srcKey);
      if (fresh) times = fresh;
    }
    auto segs = countdownSegments(w, *times, ctx.now);
    String key;
    int width = 0;
    for (auto& sg : segs) {
      key += sg.text + "\x1f";
      width += Framebuffer::measure(*sg.font, sg.text.c_str());
    }
    if (!force && key == w.drawn) return false;
    fb.fill(w.x, w.y, w.w, w.h, w.invert);
    int x = alignX(w, width);
    for (auto& sg : segs) x += fb.drawText(*sg.font, p.blob, x, w.baseline, sg.text.c_str(), ink);
    w.drawn = key;
    return true;
  }
  if (w.type == WidgetType::Map) {
    // fresh positions if there are any; else the build's while they're recent; else none
    uint32_t stamp = 0;
    const std::vector<TrainPos>* pos = ctx.positions ? ctx.positions(stamp) : nullptr;
    String key;
    if (pos) key = "f" + String(stamp);
    else if (ctx.now - (time_t)w.seen < (time_t)POS_MAX_AGE_S) { pos = &w.positions; key = "b"; }
    else key = "n";
    if (!force && key == w.drawn) return false;
    renderMap(fb, p, w, pos);
    w.drawn = key;
    return true;
  }
  if (w.type == WidgetType::Dot) {  // a disc online, a ring offline (kitchen/live.py dot_pixels)
    String key = ctx.online ? "1" : "0";
    if (!force && key == w.drawn) return false;
    fb.fill(w.x, w.y, w.w, w.h, false);
    int d = w.w, inner = d - 2 * w.lw;
    for (int j = 0; j < d; j++)
      for (int i = 0; i < d; i++) {
        int dx = 2 * i + 1 - d, dy = 2 * j + 1 - d, r2 = dx * dx + dy * dy;  // doubled, from the centre
        if (r2 <= d * d && (ctx.online || r2 > inner * inner)) fb.set(w.x + i, w.y + j, true);
      }
    w.drawn = key;
    return true;
  }
  if (w.type == WidgetType::Bar) {  // the share of the wait for new pages still to go (kitchen/live.py bar_width)
    int fill = 0;
    if (ctx.barEnd > ctx.barStart) {
      int64_t span = (int64_t)ctx.barEnd - ctx.barStart;
      int64_t left = (int64_t)ctx.barEnd - (int64_t)(ctx.now - ctx.now % 60);  // as of the minute: moves with the clock
      left = left < 0 ? 0 : (left > span ? span : left);
      fill = (int)(w.w * left / span);
    }
    String key(fill);
    if (!force && key == w.drawn) return false;
    fb.fill(w.x, w.y, w.w, w.h, false);
    if (fill) fb.fill(w.x, w.y, fill, w.h, true);
    w.drawn = key;
    return true;
  }
  if (w.type == WidgetType::Cycle) {
    size_t idx = (size_t)((ctx.now / w.every) % w.frames.size());
    String key(idx);
    if (!force && key == w.drawn) return false;
    auto& fr = w.frames[idx];
    fb.copy(w.x, w.y, p.blob + fr.first, w.w, w.h);
    w.drawn = key;
    return true;
  }
  return false;
}
