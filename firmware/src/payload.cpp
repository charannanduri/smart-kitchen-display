#include "payload.h"

#include <algorithm>
#include <esp_heap_caps.h>
#include <mbedtls/gcm.h>
#include <strings.h>

namespace {

// Keep the (large) manifest document in PSRAM.
struct SpiRamAllocator : ArduinoJson::Allocator {
  void* allocate(size_t n) override { return heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT); }
  void deallocate(void* p) override { heap_caps_free(p); }
  void* reallocate(void* p, size_t n) override {
    return heap_caps_realloc(p, n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  }
};
SpiRamAllocator spiram;

uint8_t* bigAlloc(size_t n) {
  auto* p = (uint8_t*)heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return p ? p : (uint8_t*)malloc(n);
}

uint32_t atLeast(uint32_t v, uint32_t lo) { return v < lo ? lo : v; }

}  // namespace

const char* const ROUTES[ROUTE_COUNT] = {"Red", "Blue", "Brn", "G", "Org", "P", "Pink", "Y"};

int routeIndex(const char* code) {
  if (!code) return -1;
  for (int i = 0; i < ROUTE_COUNT; i++)
    if (strcasecmp(code, ROUTES[i]) == 0) return i;
  return -1;
}

const Glyph* Font::find(uint32_t cp) const {
  auto it = std::lower_bound(glyphs.begin(), glyphs.end(), cp, [](const Glyph& g, uint32_t c) { return g.cp < c; });
  if (it != glyphs.end() && it->cp == cp) return &*it;
  return nullptr;
}

bool decryptPayload(const uint8_t* in, size_t len, const uint8_t key[32], uint8_t** out, size_t* outLen, String& err) {
  if (len >= 4 && memcmp(in, "KDP0", 4) == 0) {  // unencrypted (local testing only)
    *outLen = len - 4;
    *out = bigAlloc(*outLen);
    if (!*out) { err = "out of memory"; return false; }
    memcpy(*out, in + 4, *outLen);
    return true;
  }
  if (len < 4 + 12 + 16 || memcmp(in, "KDP1", 4) != 0) { err = "not a display payload"; return false; }
  const uint8_t* nonce = in + 4;
  const uint8_t* ct = in + 16;
  size_t ctLen = len - 16 - 16;
  const uint8_t* tag = in + len - 16;
  *out = bigAlloc(ctLen);
  if (!*out) { err = "out of memory"; return false; }
  mbedtls_gcm_context gcm;
  mbedtls_gcm_init(&gcm);
  int rc = mbedtls_gcm_setkey(&gcm, MBEDTLS_CIPHER_ID_AES, key, 256);
  if (rc == 0) rc = mbedtls_gcm_auth_decrypt(&gcm, ctLen, nonce, 12, (const uint8_t*)"KDP1", 4, tag, 16, ct, *out);
  mbedtls_gcm_free(&gcm);
  if (rc != 0) {
    heap_caps_free(*out);
    *out = nullptr;
    err = rc == MBEDTLS_ERR_GCM_AUTH_FAILED ? "wrong display key (authentication failed)" : "decrypt error " + String(rc);
    return false;
  }
  *outLen = ctLen;
  return true;
}

Payload::~Payload() {
  delete doc_;
  if (plain_) heap_caps_free(plain_);
}

const Font* Payload::font(const char* name) const {
  for (auto& f : fonts)
    if (strcmp(f.name, name) == 0) return &f;
  return nullptr;
}

static int hhmm(JsonVariantConst v) { return v.isNull() ? -1 : v.as<int>(); }

bool Payload::load(uint8_t* data, size_t len, const uint8_t key[32], String& err) {
  size_t plainLen = 0;
  bool ok = decryptPayload(data, len, key, &plain_, &plainLen, err);
  heap_caps_free(data);
  if (!ok) return false;
  if (plainLen < 8 || memcmp(plain_, "KDPL", 4) != 0) { err = "bad payload header"; return false; }
  uint32_t mlen;
  memcpy(&mlen, plain_ + 4, 4);
  if (8 + mlen > plainLen) { err = "truncated payload"; return false; }
  blob = plain_ + 8 + mlen;
  blobLen = plainLen - 8 - mlen;

  doc_ = new JsonDocument(&spiram);
  // zero-copy: strings point into plain_, which lives as long as this Payload
  DeserializationError de = deserializeJson(*doc_, (char*)(plain_ + 8), mlen);
  if (de) { err = String("manifest: ") + de.c_str(); return false; }
  JsonObject m = doc_->as<JsonObject>();
  if ((int)m["v"] != 1) { err = "unsupported payload version"; return false; }

  Settings& s = settings;
  s.generated = m["gen"] | 0;
  s.tz = (const char*)(m["tz"] | "");
  s.fahrenheit = strcmp(m["units"] | "F", "F") == 0;
  s.checkSeconds = atLeast(m["check"] | 300, 60);
  s.fullRefreshMinutes = atLeast(m["full"] | 60, 5);
  if (m["quiet"].is<JsonArray>()) {
    s.quietStart = hhmm(m["quiet"][0]);
    s.quietEnd = hhmm(m["quiet"][1]);
  }
  s.pageTimeoutSeconds = m["timeout"] | 600;
  s.battery = strcmp(m["power"] | "plugged", "battery") == 0;
  s.wakeMinutes = m["wake"] | 30;
  s.firmwareUrl = (const char*)(m["fw"] | "");
  JsonObject cta = m["prov"]["cta"];
  if (!cta.isNull()) {
    s.ctaKey = (const char*)(cta["key"] | "");
    s.ctaPollSeconds = atLeast(cta["poll"] | 60, 30);
    for (JsonVariant id : cta["mapids"].as<JsonArray>()) s.ctaMapIds.push_back(id.as<const char*>());
  }
  JsonObject pos = m["prov"]["pos"];
  if (!pos.isNull()) {
    s.posKey = (const char*)(pos["key"] | "");
    s.posPollSeconds = atLeast(pos["poll"] | 60, 30);
    for (JsonVariant r : pos["rt"].as<JsonArray>()) {
      if (routeIndex(r.as<const char*>()) < 0) continue;
      if (s.posRoutes.length()) s.posRoutes += ",";
      s.posRoutes += r.as<const char*>();
    }
  }
  JsonObject live = m["prov"]["live"];
  if (!live.isNull()) {
    s.liveUrl = (const char*)(live["url"] | "");
    s.liveToken = (const char*)(live["token"] | "");
    s.liveBody = (const char*)(live["body"] | "{}");
    s.livePollSeconds = atLeast(live["poll"] | 60, 30);
  }

  for (JsonPair fp : m["fonts"].as<JsonObject>()) {
    Font f;
    f.name = fp.key().c_str();
    JsonObject fo = fp.value();
    f.asc = fo["asc"];
    f.desc = fo["desc"];
    f.upper = (int)fo["up"] == 1;
    for (JsonPair gp : fo["g"].as<JsonObject>()) {
      JsonArray a = gp.value();
      Glyph g;
      g.cp = strtoul(gp.key().c_str(), nullptr, 10);
      g.adv = a[0].as<int>();
      g.x0 = a[1].as<int>();
      g.y0 = a[2].as<int>();
      g.w = a[3].as<int>();
      g.h = a[4].as<int>();
      g.off = a[5].as<uint32_t>();
      f.glyphs.push_back(g);
    }
    std::sort(f.glyphs.begin(), f.glyphs.end(), [](const Glyph& a, const Glyph& b) { return a.cp < b.cp; });
    fonts.push_back(std::move(f));
  }

  for (JsonObject po : m["pages"].as<JsonArray>()) {
    Page p;
    p.id = po["id"] | "";
    p.imgOff = po["img"]["o"];
    p.imgLen = po["img"]["n"];
    if (p.imgOff + p.imgLen > blobLen) { err = "page image out of range"; return false; }
    for (JsonObject wo : po["live"].as<JsonArray>()) {
      Widget w;
      const char* t = wo["t"] | "";
      JsonArray r = wo["r"];
      w.x = r[0]; w.y = r[1]; w.w = r[2]; w.h = r[3];
      w.baseline = wo["bl"] | 0;
      const char* al = wo["al"] | "l";
      w.align = al[0];
      w.invert = (int)(wo["inv"] | 0) == 1;
      if (strcmp(t, "text") == 0) {
        w.type = WidgetType::Text;
        w.font = font(wo["f"] | "");
        w.tpl = wo["tpl"] | "";
        if (!w.font) continue;
        for (JsonArray s : wo["at"].as<JsonArray>()) w.steps.push_back({s[0].as<uint32_t>(), s[1] | ""});
        JsonObject src = wo["src"];
        if (!src.isNull()) {  // a live value: {$} in the template
          w.srcProvider = (const char*)(src["p"] | "");
          w.srcKey = (const char*)(src["k"] | "");
          w.value = wo["val"] | "";
          w.strong = (int)(wo["st"] | 1) == 1;
          if (wo["f2"].is<const char*>()) w.font2 = font(wo["f2"]);
          w.pill = wo["pill"] | 0;
          w.altDy = wo["dy2"] | 0;
        }
      } else if (strcmp(t, "cd") == 0) {
        w.type = WidgetType::Countdown;
        w.font = font(wo["f"] | "");
        w.font2 = font(wo["f2"] | "");
        w.fontUnit = font(wo["fu"] | "");
        if (!w.font || !w.font2 || !w.fontUnit) continue;
        for (JsonVariant v : wo["times"].as<JsonArray>()) w.times.push_back(v.as<uint32_t>());
        w.maxItems = wo["max"] | 3;
        w.minMinutes = wo["min"] | 0;
        w.sep = wo["sep"] | "  ";
        w.unit = wo["unit"] | " min";
        w.due = wo["due"] | "Due";
        w.empty = wo["empty"] | "-";
        JsonObject src = wo["src"];
        if (!src.isNull()) {
          w.srcProvider = (const char*)(src["p"] | "");
          w.srcKey = String((const char*)(src["s"] | "")) + "|" + (const char*)(src["r"] | "");
        }
      } else if (strcmp(t, "cycle") == 0) {
        w.type = WidgetType::Cycle;
        w.every = atLeast(wo["every"] | 60, 10);
        for (JsonArray fr : wo["frames"].as<JsonArray>()) {
          uint32_t off = fr[0], n = fr[1];
          if (off + n <= blobLen) w.frames.push_back({off, n});
        }
        if (w.frames.empty()) continue;
      } else if (strcmp(t, "map") == 0) {
        w.type = WidgetType::Map;
        w.srcProvider = (const char*)(wo["src"]["p"] | "pos");
        uint32_t bgOff = wo["bg"][0], bgLen = wo["bg"][1];
        if (w.w <= 0 || w.h <= 0 || bgOff + bgLen > blobLen || bgLen < (uint32_t)((w.w + 7) / 8) * w.h) continue;
        w.bgOff = bgOff;
        JsonArray cl = wo["clip"];
        w.clipX = cl[0]; w.clipY = cl[1]; w.clipW = cl[2]; w.clipH = cl[3]; w.clipR = cl[4];
        JsonArray pj = wo["prj"];
        w.lat0 = pj[0].as<int32_t>(); w.lon0 = pj[1].as<int32_t>(); w.sx = pj[2].as<int32_t>(); w.sy = pj[3].as<int32_t>();
        JsonObject mk = wo["mk"];
        if (!mk.isNull()) {
          uint32_t plane = (uint32_t)mk["h"].as<int>() * (((uint32_t)mk["w"].as<int>() + 7) / 8);
          uint32_t off = mk["o"];
          if (off + 2 * 16 * plane <= blobLen) {
            w.mkW = mk["w"]; w.mkH = mk["h"]; w.mkAx = mk["ax"]; w.mkAy = mk["ay"]; w.mkOff = off;
          }
        }
        w.font = font(wo["f"] | "");  // marker labels (none: no letters)
        for (JsonArray r : wo["rts"].as<JsonArray>()) {
          int ri = routeIndex(r[0] | "");
          if (ri >= 0) w.routes.push_back({(int8_t)ri, r[1] | "", (int16_t)(r[2] | 0), (int16_t)(r[3] | 0)});
        }
        for (JsonArray o : wo["ov"].as<JsonArray>()) {
          MapOverlay ov{o[0], o[1], o[2], o[3], o[4]};
          bool inside = ov.x >= w.x && ov.y >= w.y && ov.x + ov.w <= w.x + w.w && ov.y + ov.h <= w.y + w.h;
          if (inside && ov.off + (uint32_t)((ov.w + 7) / 8) * ov.h <= blobLen) w.overlays.push_back(ov);
        }
        for (JsonArray a : wo["pos"].as<JsonArray>()) {
          TrainPos tp{a[0].as<int32_t>(), a[1].as<int32_t>(), (int16_t)(a[2] | 0), (int8_t)routeIndex(a[3] | "")};
          if (tp.route >= 0) w.positions.push_back(tp);
        }
        w.seen = wo["seen"] | 0;
      } else if (strcmp(t, "dot") == 0 || strcmp(t, "bar") == 0) {
        w.type = t[0] == 'd' ? WidgetType::Dot : WidgetType::Bar;
        w.lw = wo["lw"] | 2;
        if (w.w <= 0 || w.h <= 0) continue;
      } else {
        continue;  // unknown widget type from a newer server: ignore gracefully
      }
      p.widgets.push_back(std::move(w));
    }
    pages.push_back(std::move(p));
  }
  if (pages.empty()) { err = "no pages"; return false; }
  return true;
}
