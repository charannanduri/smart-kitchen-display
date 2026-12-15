#include "net.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <WiFiManager.h>
#include <esp_wifi.h>
#include <esp_heap_caps.h>
#include <time.h>

#include "config.h"
#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

namespace {

// A Stream sink that grows a PSRAM buffer; lets HTTPClient handle chunked encoding for us.
class BufferSink : public Stream {
 public:
  explicit BufferSink(size_t cap) : cap_(cap) {}
  ~BufferSink() { if (buf_) heap_caps_free(buf_); }
  size_t write(uint8_t b) override { return write(&b, 1); }
  size_t write(const uint8_t* d, size_t n) override {
    if (len_ + n > cap_) { overflow_ = true; return 0; }
    if (len_ + n > size_) {
      size_t ns = std::max(size_ ? size_ * 2 : (size_t)65536, len_ + n);
      auto* nb = (uint8_t*)heap_caps_realloc(buf_, ns, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
      if (!nb) nb = (uint8_t*)heap_caps_realloc(buf_, ns, MALLOC_CAP_8BIT);
      if (!nb) { overflow_ = true; return 0; }
      buf_ = nb;
      size_ = ns;
    }
    memcpy(buf_ + len_, d, n);
    len_ += n;
    return n;
  }
  int available() override { return 0; }
  int read() override { return -1; }
  int peek() override { return -1; }
  void flush() override {}
  uint8_t* release() { auto* b = buf_; buf_ = nullptr; return b; }
  size_t length() const { return len_; }
  bool overflowed() const { return overflow_; }

 private:
  uint8_t* buf_ = nullptr;
  size_t len_ = 0, size_ = 0, cap_;
  bool overflow_ = false;
};

uint32_t lastReconnect = 0;

// Big JSON documents (train positions) go to PSRAM.
struct SpiRamAllocator : ArduinoJson::Allocator {
  void* allocate(size_t n) override { return heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT); }
  void deallocate(void* p) override { heap_caps_free(p); }
  void* reallocate(void* p, size_t n) override {
    return heap_caps_realloc(p, n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  }
};
SpiRamAllocator spiram;

}  // namespace

namespace net {

bool connect(uint32_t timeoutMs) {
  if (connected()) return true;  // e.g. the setup portal just connected us
  WiFi.mode(WIFI_STA);
  WiFi.setHostname("kitchen-display");
  WiFi.setAutoReconnect(true);
  if (strlen(WIFI_SSID) > 0) WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  else WiFi.begin();  // credentials saved by the setup portal
  uint32_t t0 = millis();
  while (!connected() && millis() - t0 < timeoutMs) delay(200);  // wait for an IP, not just the link
  if (connected()) {
    Serial.printf("[wifi] connected to %s, ip %s, rssi %d\n", WiFi.SSID().c_str(),
                  WiFi.localIP().toString().c_str(), WiFi.RSSI());
    return true;
  }
  Serial.println("[wifi] not connected");
  return false;
}

bool runSetupPortal(uint32_t timeoutSeconds, const char* password) {
  WiFiManager wm;
  wm.setConfigPortalTimeout(timeoutSeconds);
  wm.setTitle("Kitchen Display");
  wm.setShowInfoUpdate(false);
  // WiFiManager serves a firmware upload page (/update) even with its button hidden.
  // Firmware only comes signed, over the air (ota.cpp): refuse any upload before a byte is written.
  wm.setPreOtaUpdateCallback([] {
    Serial.println("[wifi] firmware upload through the setup page refused");
    ESP.restart();
  });
  bool ok = wm.startConfigPortal(SETUP_AP_NAME, password);  // WPA2, password shown on the display
  Serial.printf("[wifi] portal finished: %s\n", ok ? "connected" : "timed out");
  return ok;
}

bool connected() { return WiFi.status() == WL_CONNECTED && (uint32_t)WiFi.localIP() != 0; }

bool hasSavedCredentials() {
  if (strlen(WIFI_SSID) > 0) return true;
  wifi_config_t conf;
  if (esp_wifi_get_config(WIFI_IF_STA, &conf) != ESP_OK) return false;
  return conf.sta.ssid[0] != 0;
}

void keepAlive() {
  if (connected() || millis() - lastReconnect < 30000) return;
  lastReconnect = millis();
  Serial.println("[wifi] reconnecting");
  WiFi.reconnect();
}

void syncTime(const char* posixTz) {
  configTzTime(posixTz, "pool.ntp.org", "time.google.com", "time.nist.gov");
}

bool timeValid() { return time(nullptr) > 1700000000; }

static FetchResult request(const char* method, const String& url, const String& etag, const String& token,
                           const String& body, Download& out, size_t maxBytes) {
  out = Download();
  if (!connected()) { out.error = "offline"; return FetchResult::Error; }
  HTTPClient http;
  WiFiClientSecure tls;
  WiFiClient plain;
  bool https = url.startsWith("https://");
  if (https) {
    // Integrity comes from the payload's AES-GCM tag (and CTA data is public),
    // so certificate pinning would add fragility without adding safety here.
    tls.setInsecure();
    if (!http.begin(tls, url)) { out.error = "bad url"; return FetchResult::Error; }
  } else if (!http.begin(plain, url)) {
    out.error = "bad url";
    return FetchResult::Error;
  }
  http.setTimeout(20000);
  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  http.setUserAgent(String("kitchen-display/") + FW_VERSION);
  const char* keys[] = {"ETag"};
  http.collectHeaders(keys, 1);
  if (etag.length()) http.addHeader("If-None-Match", etag);
  if (token.length()) http.addHeader("Authorization", "Bearer " + token);
  int code;
  if (strcmp(method, "POST") == 0) {
    http.addHeader("Content-Type", "application/json");
    code = http.POST(body);
  } else {
    code = http.GET();
  }
  out.status = code;
  if (code == HTTP_CODE_NOT_MODIFIED) { http.end(); return FetchResult::NotModified; }
  if (code != HTTP_CODE_OK) {
    out.error = code < 0 ? http.errorToString(code) : "HTTP " + String(code);
    http.end();
    return FetchResult::Error;
  }
  BufferSink sink(maxBytes);
  int n = http.writeToStream(&sink);
  out.etag = http.header("ETag");
  http.end();
  if (n < 0 || sink.overflowed() || sink.length() == 0) {
    out.error = sink.overflowed() ? "response too large" : "read failed " + String(n);
    return FetchResult::Error;
  }
  out.len = sink.length();
  out.data = sink.release();
  return FetchResult::Ok;
}

FetchResult get(const String& url, const String& etag, Download& out, size_t maxBytes) {
  return request("GET", url, etag, "", "", out, maxBytes);
}

FetchResult postJson(const String& url, const String& token, const String& body, Download& out, size_t maxBytes) {
  return request("POST", url, "", token, body, out, maxBytes);
}

}  // namespace net

// ------------------------------------------------------------------------ CTA
namespace cta {

std::map<String, std::vector<uint32_t>> arrivals;
uint32_t lastOkEpoch = 0;

static uint32_t parseLocal(const char* s) {
  // "2026-12-13T16:44:00" in Chicago local time (TZ is set from the manifest)
  struct tm tm = {};
  if (sscanf(s, "%d-%d-%dT%d:%d:%d", &tm.tm_year, &tm.tm_mon, &tm.tm_mday, &tm.tm_hour, &tm.tm_min, &tm.tm_sec) != 6)
    return 0;
  tm.tm_year -= 1900;
  tm.tm_mon -= 1;
  tm.tm_isdst = -1;
  return (uint32_t)mktime(&tm);
}

bool poll(const String& apiKey, const std::vector<String>& mapIds) {
  if (apiKey.isEmpty() || mapIds.empty()) return false;
  std::map<String, std::vector<uint32_t>> next;
  JsonDocument filter;
  filter["ctatt"]["errCd"] = true;
  filter["ctatt"]["eta"][0]["stpId"] = true;
  filter["ctatt"]["eta"][0]["rt"] = true;
  filter["ctatt"]["eta"][0]["arrT"] = true;
  for (auto& id : mapIds) {
    Download d;
    String url = "https://lapi.transitchicago.com/api/1.0/ttarrivals.aspx?outputType=JSON&max=40&key=" + apiKey +
                 "&mapid=" + id;
    if (net::get(url, "", d, 256 * 1024) != FetchResult::Ok) {
      Serial.printf("[cta] %s: %s\n", id.c_str(), d.error.c_str());
      return false;
    }
    JsonDocument doc;
    DeserializationError e = deserializeJson(doc, (const char*)d.data, d.len, DeserializationOption::Filter(filter));
    heap_caps_free(d.data);
    if (e) { Serial.printf("[cta] parse: %s\n", e.c_str()); return false; }
    const char* err = doc["ctatt"]["errCd"] | "0";
    if (strcmp(err, "0") != 0) { Serial.printf("[cta] api error %s\n", err); return false; }
    for (JsonObject eta : doc["ctatt"]["eta"].as<JsonArray>()) {
      String key = String((const char*)(eta["stpId"] | "")) + "|" + (const char*)(eta["rt"] | "");
      uint32_t t = parseLocal(eta["arrT"] | "");
      if (t) next[key].push_back(t);
    }
  }
  arrivals.swap(next);
  lastOkEpoch = time(nullptr);
  Serial.printf("[cta] %u routes updated\n", (unsigned)arrivals.size());
  return true;
}

void store(JsonObjectConst etas) {
  std::map<String, std::vector<uint32_t>> next;
  for (JsonPairConst kv : etas) {
    for (JsonVariantConst t : kv.value().as<JsonArrayConst>()) {
      uint32_t e = parseLocal(t | "");
      if (e) next[kv.key().c_str()].push_back(e);
    }
  }
  arrivals.swap(next);
  lastOkEpoch = time(nullptr);
}

const std::vector<uint32_t>* lookup(const String& key, time_t now) {
  if (!lastOkEpoch || now - (time_t)lastOkEpoch > 600) return nullptr;  // too old: use the server's copy
  auto it = arrivals.find(key);
  if (it == arrivals.end()) {
    static const std::vector<uint32_t> none;
    return &none;  // fresh data says: no trains for this platform right now
  }
  return &it->second;
}

}  // namespace cta

// ------------------------------------------------------------- train positions
namespace trains {

static std::vector<TrainPos> positions;
static uint32_t lastOkEpoch = 0;

// "41.87389" -> 4187389 (1e-5 degrees), exactly, without floating point.
static bool parseE5(const char* s, int32_t& out) {
  if (!s || !*s) return false;
  bool neg = *s == '-';
  if (neg || *s == '+') s++;
  int64_t v = 0;
  int frac = -1;
  for (; *s; s++) {
    if (*s == '.' && frac < 0) { frac = 0; continue; }
    if (*s < '0' || *s > '9') return false;
    if (frac >= 5) continue;  // finer than 1e-5: dropped
    v = v * 10 + (*s - '0');
    if (frac >= 0) frac++;
  }
  for (frac = frac < 0 ? 0 : frac; frac < 5; frac++) v *= 10;
  out = (int32_t)(neg ? -v : v);
  return true;
}

// A plausible train position; one without a GPS fix reports 0, 0 (in_chicago() in kitchen/live.py).
static bool inChicago(int32_t lat, int32_t lon) {
  return lat > 4150000 && lat < 4230000 && lon > -8810000 && lon < -8740000;
}

static void addTrain(std::vector<TrainPos>& out, JsonObjectConst t, int route) {
  TrainPos p;
  if (!parseE5(t["lat"] | "", p.lat) || !parseE5(t["lon"] | "", p.lon) || !inChicago(p.lat, p.lon)) return;
  p.heading = (int16_t)(atoi(t["heading"] | "0") % 360);
  p.route = (int8_t)route;
  out.push_back(p);
}

bool poll(const String& apiKey, const String& routes) {
  if (apiKey.isEmpty() || routes.isEmpty()) return false;
  Download d;
  String url = "https://lapi.transitchicago.com/api/1.0/ttpositions.aspx?outputType=JSON&key=" + apiKey +
               "&rt=" + routes;
  if (net::get(url, "", d, 256 * 1024) != FetchResult::Ok) {
    Serial.printf("[trains] %s\n", d.error.c_str());
    return false;
  }
  JsonDocument filter;
  filter["ctatt"]["errCd"] = true;
  filter["ctatt"]["route"][0]["@name"] = true;
  filter["ctatt"]["route"][0]["train"] = true;  // a list, or one train on its own
  JsonDocument doc(&spiram);
  DeserializationError e = deserializeJson(doc, (const char*)d.data, d.len, DeserializationOption::Filter(filter));
  heap_caps_free(d.data);
  if (e) { Serial.printf("[trains] parse: %s\n", e.c_str()); return false; }
  const char* err = doc["ctatt"]["errCd"] | "0";
  if (strcmp(err, "0") != 0) { Serial.printf("[trains] api error %s\n", err); return false; }
  std::vector<TrainPos> next;
  JsonVariantConst rs = doc["ctatt"]["route"];
  auto route = [&](JsonObjectConst r) {
    int ri = routeIndex(r["@name"] | "");
    if (ri < 0) return;
    JsonVariantConst tr = r["train"];
    if (tr.is<JsonArrayConst>()) for (JsonObjectConst t : tr.as<JsonArrayConst>()) addTrain(next, t, ri);
    else if (tr.is<JsonObjectConst>()) addTrain(next, tr.as<JsonObjectConst>(), ri);
  };
  if (rs.is<JsonArrayConst>()) for (JsonObjectConst r : rs.as<JsonArrayConst>()) route(r);
  else if (rs.is<JsonObjectConst>()) route(rs.as<JsonObjectConst>());
  positions.swap(next);
  lastOkEpoch = time(nullptr);
  Serial.printf("[trains] %u positions\n", (unsigned)positions.size());
  return true;
}

void store(JsonArrayConst pos) {
  std::vector<TrainPos> next;
  next.reserve(pos.size());
  for (JsonArrayConst a : pos) {
    TrainPos p{a[0].as<int32_t>(), a[1].as<int32_t>(), (int16_t)(a[2] | 0), (int8_t)routeIndex(a[3] | "")};
    if (p.route >= 0) next.push_back(p);
  }
  positions.swap(next);
  lastOkEpoch = time(nullptr);
}

const std::vector<TrainPos>* lookup(time_t now, uint32_t& stamp) {
  if (!lastOkEpoch || now - (time_t)lastOkEpoch >= (time_t)POS_MAX_AGE_S) return nullptr;  // the build's
  stamp = lastOkEpoch;
  return &positions;
}

}  // namespace trains

// ------------------------------------------------------------------- live API
namespace live {

static std::map<String, LiveValue> values;
static uint32_t lastOkEpoch = 0;

bool poll(const String& url, const String& token, const String& body) {
  if (url.isEmpty()) return false;
  Download d;
  if (net::postJson(url, token, body, d) != FetchResult::Ok) {
    Serial.printf("[live] %s\n", d.error.c_str());
    return false;
  }
  JsonDocument doc(&spiram);  // with train positions it can run to tens of kB
  DeserializationError e = deserializeJson(doc, (const char*)d.data, d.len);
  heap_caps_free(d.data);
  if (e) { Serial.printf("[live] parse: %s\n", e.c_str()); return false; }
  std::map<String, LiveValue> next;
  for (JsonPair kv : doc["v"].as<JsonObject>()) {
    JsonArray a = kv.value();
    LiveValue v;
    v.text = (const char*)(a[0] | "");
    v.strong = (int)(a[1] | 1) == 1;
    next[kv.key().c_str()] = v;
  }
  values.swap(next);
  lastOkEpoch = time(nullptr);
  if (doc["cta"].is<JsonObject>()) cta::store(doc["cta"].as<JsonObjectConst>());
  if (doc["pos"].is<JsonArray>()) trains::store(doc["pos"].as<JsonArrayConst>());
  Serial.printf("[live] %u values%s%s\n", (unsigned)values.size(), doc["cta"].is<JsonObject>() ? " + arrivals" : "",
                doc["pos"].is<JsonArray>() ? " + positions" : "");
  return true;
}

const LiveValue* lookup(const String& key, time_t now) {
  if (!lastOkEpoch || now - (time_t)lastOkEpoch > 600) return nullptr;  // too old: the build's values
  auto it = values.find(key);
  return it == values.end() ? nullptr : &it->second;  // not in the reply: the build's value
}

}  // namespace live
