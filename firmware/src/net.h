#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>
#include <map>
#include <vector>

#include "payload.h"

enum class FetchResult { Ok, NotModified, Error };

struct Download {
  uint8_t* data = nullptr;  // heap_caps_malloc'd; caller frees (or hands to Payload)
  size_t len = 0;
  String etag;
  int status = 0;
  String error;
};

namespace net {
bool connect(uint32_t timeoutMs);             // stored or compiled-in credentials
bool runSetupPortal(uint32_t timeoutSeconds);  // blocking captive portal
bool connected();
bool hasSavedCredentials();                    // from the setup portal (or compiled in)
void keepAlive();                              // reconnect if dropped
void syncTime(const char* posixTz);
bool timeValid();
FetchResult get(const String& url, const String& etag, Download& out, size_t maxBytes = 2 * 1024 * 1024);
// POST a JSON body with a bearer token (the live API)
FetchResult postJson(const String& url, const String& token, const String& body, Download& out,
                     size_t maxBytes = 64 * 1024);
}  // namespace net

// Live CTA Train Tracker arrivals, polled by the device between server builds.
namespace cta {
// key: "<stpId>|<rt>" -> arrival epochs
extern std::map<String, std::vector<uint32_t>> arrivals;
extern uint32_t lastOkEpoch;
bool poll(const String& apiKey, const std::vector<String>& mapIds);
const std::vector<uint32_t>* lookup(const String& key, time_t now);
// Arrivals from the live API ("<stpId>|<rt>" -> local "2026-12-13T16:44:00" times)
void store(JsonObjectConst etas);
}  // namespace cta

// The live API (worker/): one request a minute for scores, game clocks,
// temperatures and trains. Values older than 10 minutes are ignored.
namespace live {
bool poll(const String& url, const String& token, const String& body);
const LiveValue* lookup(const String& key, time_t now);
}  // namespace live
