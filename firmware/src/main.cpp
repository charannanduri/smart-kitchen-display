// Kitchen Display firmware — reTerminal E1001
//
// The server renders every page; this firmware shows them and keeps the "live"
// parts current between builds: clock, date, CTA countdowns, indoor climate,
// rotating headlines. See README.md for the architecture.
#include <Arduino.h>
#include <Fonts/FreeSans12pt7b.h>
#include <Fonts/FreeSans9pt7b.h>
#include <Fonts/FreeSansBold18pt7b.h>
#include <GxEPD2_BW.h>
#include <LittleFS.h>
#include <SPI.h>
#include <WiFi.h>
#include <esp_heap_caps.h>
#include <driver/rtc_io.h>
#include <esp_sleep.h>
#include <esp_sntp.h>
#include <sys/time.h>

#include "board.h"
#include "config.h"
#include "net.h"
#include "ota.h"
#include "payload.h"
#include "render.h"
#if __has_include("secrets.h")
#include "secrets.h"
#else
#warning "include/secrets.h not found: using secrets.example.h (run tools/provision.py)"
#include "secrets.example.h"
#endif

// A quarter-height page buffer is plenty for the rare system screens; dashboards
// go through our own full framebuffer straight to the panel.
GxEPD2_BW<GxEPD2_750_GDEY075T7, GxEPD2_750_GDEY075T7::HEIGHT / 4> display(
    GxEPD2_750_GDEY075T7(PIN_EPD_CS, PIN_EPD_DC, PIN_EPD_RST, PIN_EPD_BUSY));

static Framebuffer fb;
static uint8_t* shown = nullptr;  // what the panel currently shows, to skip no-op refreshes
static Payload* payload = nullptr;
static uint8_t displayKey[32];
static bool keyOk = false;
static String etag;

RTC_DATA_ATTR static int rtcPage = 0;  // survives deep sleep (battery mode)
RTC_DATA_ATTR static time_t lastFirmwareCheck = 0;

static int page = 0;
static uint32_t lastCtaMs = 0, lastPosMs = 0, lastLiveMs = 0, pageChangedMs = 0, lastClimateMs = 0, lastBatteryMs = 0;
static time_t lastFullRefresh = 0;
static int lastMinute = -1;
static bool wasQuiet = false;
static bool rtcNeedsWrite = false;
static bool liveDirty = false;
static LiveContext ctx;

// Looking for new pages. The server builds them every `check` seconds, so once new ones
// arrive the next look is a little before they're due, then every RETRY_S until they're
// there: the display locks onto the server's rhythm and picks each build up within about
// RETRY_S. The bar at the bottom counts down to when they're due.
constexpr uint32_t EARLY_S = 30, RETRY_S = 30, LATE_S = 120;
enum class Look : uint8_t { Failed, Same, New };
static Look lastLook = Look::Failed;
static bool reachable = false;  // the last look got an answer
static uint32_t nextLookMs = 0;

// ---------------------------------------------------------------- panel I/O
static void remember() {
  if (shown) memcpy(shown, fb.data(), FB_SIZE);
}

static void panelFull() {
  display.epd2.writeImageForFullRefresh(fb.data(), 0, 0, EPD_W, EPD_H, true);
  display.epd2.refresh(false);
  display.epd2.writeImageAgain(fb.data(), 0, 0, EPD_W, EPD_H, true);
  display.epd2.powerOff();
  lastFullRefresh = time(nullptr);
  remember();
}

// Fast, flicker-free differential update. Skipped when nothing changed.
static void panelPartial() {
  if (shown && memcmp(shown, fb.data(), FB_SIZE) == 0) {
    Serial.println("[draw] unchanged, no refresh");
    return;
  }
  display.epd2.writeImage(fb.data(), 0, 0, EPD_W, EPD_H, true);
  display.epd2.refresh(true);
  display.epd2.writeImageAgain(fb.data(), 0, 0, EPD_W, EPD_H, true);
  display.epd2.powerOff();
  remember();
}

static void systemScreen(const char* title, const String& l1, const String& l2 = "", const String& l3 = "") {
  Serial.printf("[screen] %s | %s | %s | %s\n", title, l1.c_str(), l2.c_str(), l3.c_str());
  display.setRotation(0);
  display.setFullWindow();
  display.firstPage();
  do {
    display.fillScreen(GxEPD_WHITE);
    display.setTextColor(GxEPD_BLACK);
    display.fillRect(48, 96, 60, 6, GxEPD_BLACK);
    display.setFont(&FreeSansBold18pt7b);
    display.setCursor(48, 150);
    display.print(title);
    display.setFont(&FreeSans12pt7b);
    int y = 200;
    for (const String* l : {&l1, &l2, &l3}) {
      if (l->length()) {
        display.setCursor(48, y);
        display.print(*l);
        y += 38;
      }
    }
    display.setFont(&FreeSans9pt7b);
    display.setCursor(48, 440);
    display.printf("Kitchen Display %s", FW_VERSION);
  } while (display.nextPage());
  display.powerOff();
  if (shown) memset(shown, 0xA5, FB_SIZE);  // force the next dashboard draw to refresh
  lastFullRefresh = 0;
}

// ---------------------------------------------------------------- helpers
static bool parseKey(const char* hex) {
  if (strlen(hex) != 64) return false;
  bool nonzero = false;
  for (int i = 0; i < 32; i++) {
    char b[3] = {hex[2 * i], hex[2 * i + 1], 0};
    char* end;
    displayKey[i] = (uint8_t)strtoul(b, &end, 16);
    if (*end) return false;
    nonzero |= displayKey[i] != 0;
  }
  return nonzero;
}

static int minuteOfDay(time_t t) {
  struct tm tm;
  localtime_r(&t, &tm);
  return tm.tm_hour * 60 + tm.tm_min;
}

static bool inQuietHours(time_t now) {
  if (!payload) return false;
  int s = payload->settings.quietStart, e = payload->settings.quietEnd;
  if (s < 0 || e < 0 || s == e) return false;
  int m = minuteOfDay(now);
  return s < e ? (m >= s && m < e) : (m >= s || m < e);
}

static bool pageUses(const char* provider) {
  if (!payload) return false;
  for (auto& w : payload->pages[page].widgets)
    if (w.srcProvider == provider) return true;
  return false;
}

static bool hasLiveApi() { return payload && payload->settings.liveUrl.length(); }

// One request to the live API: scores, game clocks, temperatures and trains.
static bool pollLive() {
  lastLiveMs = millis();
  return live::poll(payload->settings.liveUrl, payload->settings.liveToken, payload->settings.liveBody);
}

static void updateContext() {
  ctx.now = time(nullptr);
  ctx.online = net::connected() && reachable;
  if (payload) {
    ctx.fahrenheit = payload->settings.fahrenheit;
    ctx.generated = payload->settings.generated;
  }
  ctx.lookup = [](const String& provider, const String& key) -> const std::vector<uint32_t>* {
    if (provider == "cta") return cta::lookup(key, time(nullptr));
    return nullptr;
  };
  ctx.value = [](const String& key) -> const LiveValue* { return live::lookup(key, time(nullptr)); };
  ctx.positions = [](uint32_t& stamp) -> const std::vector<TrainPos>* { return trains::lookup(time(nullptr), stamp); };
}

// Without a live API the device asks CTA itself for the trains on its maps.
static bool pollPositions() {
  lastPosMs = millis();
  return trains::poll(payload->settings.posKey, payload->settings.posRoutes);
}

static void readSensors(bool force) {
  if (force || millis() - lastClimateMs > 60000 || !lastClimateMs) {
    lastClimateMs = millis();
    float t, h;
    if (board::readClimate(t, h)) {
      ctx.haveClimate = true;
      ctx.tempC = t;
      ctx.rh = h;
    }
  }
  if (force || millis() - lastBatteryMs > 600000 || !lastBatteryMs) {
    lastBatteryMs = millis();
    float v;
    ctx.batteryPct = board::batteryPercent(&v);
  }
}

// Draw the current page with every live widget, then refresh the panel.
// Share of the screen that differs from what the panel shows (0..1).
static float changedFraction() {
  if (!shown) return 1.0f;
  const uint8_t* a = shown;
  const uint8_t* b = fb.data();
  size_t diff = 0;
  for (size_t i = 0; i < FB_SIZE; i++) diff += a[i] != b[i];
  return (float)diff / FB_SIZE;
}

// autoFull: use a full refresh anyway if much of the screen changed (e.g. a new
// layout arrived), so the old picture doesn't linger as ghosting.
static void showPage(bool full, bool autoFull = false) {
  if (!payload) return;
  page = constrain(page, 0, (int)payload->pages.size() - 1);
  Page& p = payload->pages[page];
  updateContext();
  fb.loadPage(payload->blob + p.imgOff, p.imgLen);
  for (auto& w : p.widgets) renderWidget(fb, *payload, w, ctx, true);
  if (!full && autoFull && changedFraction() > 0.25f) full = true;
  Serial.printf("[draw] page %d (%s) %s refresh\n", page, p.id, full ? "full" : "partial");
  if (full) panelFull();
  else panelPartial();
  liveDirty = false;
  ota::confirm();  // a fresh over-the-air update has drawn a page: keep it
}

// Hourly: install a newer firmware build if one has been published (see ota.h).
static void checkFirmware() {
  if (!payload || !payload->settings.firmwareUrl.length() || !net::connected() || !net::timeValid()) return;
  time_t now = time(nullptr);
  if (lastFirmwareCheck && now - lastFirmwareCheck < 3600) return;
  lastFirmwareCheck = now;
  Serial.printf("[ota] %s\n", ota::update(payload->settings.firmwareUrl, displayKey).c_str());
}

// Re-evaluate live widgets; partial-refresh only if something visibly changed.
static void refreshLive() {
  if (!payload) return;
  updateContext();
  bool changed = false;
  for (auto& w : payload->pages[page].widgets) changed |= renderWidget(fb, *payload, w, ctx, false);
  if (changed) {
    Serial.println("[draw] live update");
    panelPartial();
  }
  liveDirty = false;
}

static void applySettings() {
  const String& tz = payload->settings.tz;
  if (tz.length() && tz != String(getenv("TZ") ? getenv("TZ") : "")) {
    Serial.printf("[time] TZ %s\n", tz.c_str());
    net::syncTime(tz.c_str());
  }
}

static bool loadCached() {
  File f = LittleFS.open("/payload.bin", "r");
  if (!f) return false;
  size_t n = f.size();
  auto* buf = (uint8_t*)heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!buf) { f.close(); return false; }
  f.read(buf, n);
  f.close();
  auto* np = new Payload();
  String err;
  if (!np->load(buf, n, displayKey, err)) {
    Serial.printf("[cache] invalid: %s\n", err.c_str());
    delete np;
    return false;
  }
  payload = np;
  File e = LittleFS.open("/etag.txt", "r");
  if (e) { etag = e.readString(); e.close(); }
  Serial.printf("[cache] loaded build from %lu, %u pages\n", (unsigned long)payload->settings.generated,
                (unsigned)payload->pages.size());
  return true;
}

// When to look for new pages next (see Look).
static void scheduleLook() {
  uint32_t every = payload ? payload->settings.checkSeconds : DEFAULT_CHECK_S;
  uint32_t early = min(EARLY_S, every / 4);
  time_t now = time(nullptr), due = ctx.barEnd;
  uint32_t wait;
  if (lastLook == Look::New) wait = every - early;
  else if (due && now + (time_t)early < due) wait = due - early - now;          // not due yet
  else if (due && now < due + (time_t)LATE_S) wait = RETRY_S;                    // due: any moment now
  else wait = LATE_S;                                                            // late, or not known yet
  nextLookMs = millis() + wait * 1000UL;
}

// New pages have arrived: the bar starts again, running out when the next are due.
static void restartBar() {
  ctx.barStart = time(nullptr);
  ctx.barEnd = payload->settings.battery ? ctx.barStart  // asleep between looks: no bar
                                         : ctx.barStart + payload->settings.checkSeconds;
}

static bool fetchBuild(bool force);

// Fetch the latest build. Returns true if one was installed and drawn.
static bool checkForUpdate(bool force) {
  bool drawn = fetchBuild(force);
  scheduleLook();
  return drawn;
}

static bool fetchBuild(bool force) {
  lastLook = Look::Failed;
  reachable = false;
  if (!keyOk || !net::connected()) return false;
  board::led(true);
  Download d;
  FetchResult r = net::get(FRAME_URL, force ? String() : etag, d);
  board::led(false);
  if (r == FetchResult::NotModified) {
    Serial.println("[update] not modified");
    lastLook = Look::Same;
    reachable = true;
    return false;
  }
  if (r == FetchResult::Error) {
    Serial.printf("[update] failed: %s\n", d.error.c_str());
    return false;
  }
  reachable = true;
  lastLook = Look::Same;
  // keep a copy on flash so a reboot (or an outage) still shows the last build
  File f = LittleFS.open("/payload.new", "w");
  if (f) { f.write(d.data, d.len); f.close(); }
  auto* np = new Payload();
  String err;
  if (!np->load(d.data, d.len, displayKey, err)) {  // takes ownership of d.data
    Serial.printf("[update] rejected: %s\n", err.c_str());
    delete np;
    LittleFS.remove("/payload.new");
    if (!payload) systemScreen("Can't read the dashboard", err, "Check that the display key matches the server.");
    return false;
  }
  LittleFS.remove("/payload.bin");
  LittleFS.rename("/payload.new", "/payload.bin");
  etag = d.etag;
  File e = LittleFS.open("/etag.txt", "w");
  if (e) { e.print(etag); e.close(); }
  bool first = payload == nullptr;
  if (first || np->settings.generated != payload->settings.generated) lastLook = Look::New;
  delete payload;
  payload = np;
  if (lastLook == Look::New) restartBar();
  Serial.printf("[update] new build %lu (%u bytes, %u pages)\n", (unsigned long)payload->settings.generated,
                (unsigned)d.len, (unsigned)payload->pages.size());
  applySettings();
  showPage(first || lastFullRefresh == 0, true);  // small changes update in place, big ones refresh fully
  return true;
}

// Network time first, so the first dashboard draw already shows the right time.
static void syncClock() {
  net::syncTime(payload && payload->settings.tz.length() ? payload->settings.tz.c_str() : DEFAULT_TZ);
  for (int i = 0; i < 50 && !net::timeValid(); i++) delay(200);
  Serial.printf("[time] %s\n", net::timeValid() ? "synced" : "not synced");
}

static void enterSetupPortal() {
  // A new password each time, shown only on this screen: only someone standing at the
  // display can join its setup network.
  const char* chars = "abcdefghjkmnpqrstuvwxyz23456789";
  char pass[11];
  for (int i = 0; i < 10; i++) pass[i] = chars[esp_random() % 31];
  pass[10] = 0;
  systemScreen("Wi-Fi setup", String("On your phone, join \"") + SETUP_AP_NAME + "\"",
               String("Password: ") + pass, "Then pick your home network and enter its password.");
  net::runSetupPortal(600, pass);
  if (net::connect(20000)) {
    systemScreen("Connected", "Fetching your dashboard...");
    syncClock();
    if (!checkForUpdate(true) && payload) showPage(true);
  } else if (payload) {
    showPage(true);
  }
}

static void goToSleep(uint32_t minutes) {
  rtcPage = page;
  display.hibernate();
  // ESP-IDF 4.4 can't wake on "any of several pins low", so: green on ext0, right on ext1.
  for (gpio_num_t g : {(gpio_num_t)PIN_BTN_GREEN, (gpio_num_t)PIN_BTN_RIGHT}) {
    rtc_gpio_pullup_en(g);
    rtc_gpio_pulldown_dis(g);
  }
  esp_sleep_enable_ext0_wakeup((gpio_num_t)PIN_BTN_GREEN, 0);
  esp_sleep_enable_ext1_wakeup(1ULL << PIN_BTN_RIGHT, ESP_EXT1_WAKEUP_ALL_LOW);
  esp_sleep_enable_timer_wakeup((uint64_t)minutes * 60ULL * 1000000ULL);
  Serial.printf("[power] sleeping %u min\n", (unsigned)minutes);
  Serial.flush();
  esp_deep_sleep_start();
}

static void onButton(board::Button b) {
  if (b == board::NONE) return;
  board::led(true);
  delay(40);
  board::led(false);
  Serial.printf("[button] %d\n", (int)b);
  if (b == board::GREEN_LONG) { enterSetupPortal(); return; }
  if (!payload) {
    if (b == board::GREEN) checkForUpdate(true);
    return;
  }
  int n = payload->pages.size();
  pageChangedMs = millis();
  if (b == board::RIGHT) { page = (page + 1) % n; showPage(false); }
  else if (b == board::LEFT) { page = (page + n - 1) % n; showPage(false); }
  else if (b == board::GREEN) {
    page = 0;
    lastCtaMs = 0;
    if (hasLiveApi()) pollLive();
    else if (payload->settings.ctaKey.length()) cta::poll(payload->settings.ctaKey, payload->settings.ctaMapIds);
    if (!hasLiveApi() && payload->settings.posKey.length()) lastPosMs = 0;  // the map page polls when shown
    if (!checkForUpdate(true)) showPage(true);
  }
}

// ---------------------------------------------------------------- setup/loop
void setup() {
  Serial.begin(115200);
  delay(50);
  Serial.printf("\n\n=== Kitchen Display %s, build %lu ===\n", FW_VERSION, (unsigned long)FW_BUILD);
  board::begin();
  keyOk = parseKey(DISPLAY_KEY_HEX);

  SPI.begin(PIN_EPD_SCK, -1, PIN_EPD_MOSI, PIN_EPD_CS);
  display.init(0, true, 2, false, SPI, SPISettings(4000000, MSBFIRST, SPI_MODE0));
  if (!fb.begin()) Serial.println("[fb] allocation failed");
  shown = (uint8_t*)heap_caps_malloc(FB_SIZE, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!LittleFS.begin(true)) Serial.println("[fs] LittleFS mount failed");
  Serial.printf("[mem] heap %u, psram %u\n", (unsigned)ESP.getFreeHeap(), (unsigned)ESP.getFreePsram());

  setenv("TZ", DEFAULT_TZ, 1);
  tzset();
  time_t rtc;
  if (board::rtcRead(rtc)) {
    struct timeval tv = {rtc, 0};
    settimeofday(&tv, nullptr);
    Serial.printf("[time] from RTC: %ld\n", (long)rtc);
  }
  sntp_set_time_sync_notification_cb([](struct timeval*) { rtcNeedsWrite = true; });

  esp_sleep_wakeup_cause_t wake = esp_sleep_get_wakeup_cause();
  bool fromSleep = wake == ESP_SLEEP_WAKEUP_TIMER || wake == ESP_SLEEP_WAKEUP_EXT0 || wake == ESP_SLEEP_WAKEUP_EXT1;
  if (fromSleep) page = rtcPage;
  if (wake == ESP_SLEEP_WAKEUP_EXT1) page++;           // right button: next page
  else if (wake == ESP_SLEEP_WAKEUP_EXT0) page = 0;    // green button: home

  if (!keyOk) {
    systemScreen("Almost there", "This display has no key yet.", "Run tools/provision.py and flash again.");
  }
  bool cached = keyOk && loadCached();
  bool drawn = false;
  if (cached) {
    if (page < 0) page = payload->pages.size() - 1;
    applySettings();
    if (net::timeValid()) {
      showPage(true);  // last build, straight from flash, before Wi-Fi is even up
      drawn = true;
    }
  } else if (!fromSleep) {
    systemScreen("Kitchen Display", "Connecting to Wi-Fi...");
  }

  bool online = net::connect(20000);
  if (!online && !net::hasSavedCredentials()) {  // first boot: no Wi-Fi configured yet
    enterSetupPortal();
    online = net::connected();
    drawn = drawn || payload != nullptr;  // the portal already fetched and drew it
  }
  if (online && !net::timeValid()) syncClock();
  else if (online) net::syncTime(payload && payload->settings.tz.length() ? payload->settings.tz.c_str() : DEFAULT_TZ);
  readSensors(true);
  bool updated = checkForUpdate(false);
  if (!updated && payload) showPage(!drawn);  // already on screen: just bring the live parts up to date
  if (!payload) {
    String host = String(FRAME_URL);
    host.replace("https://", "");
    host.replace("http://", "");
    systemScreen("Waiting for the first update", online ? "Online. Looking for your dashboard at:" : "No Wi-Fi yet.",
                 online ? host.substring(0, 60) : "Hold the green button 5 s to set up Wi-Fi.",
                 "It will appear here automatically.");
  }
  checkFirmware();
  pageChangedMs = millis();

  if (payload && payload->settings.battery) goToSleep(payload->settings.wakeMinutes);
}

void loop() {
  onButton(board::pollButtons());
  net::keepAlive();

  if (rtcNeedsWrite && net::timeValid()) {
    rtcNeedsWrite = false;
    board::rtcWrite(time(nullptr));
    Serial.println("[time] RTC updated from NTP");
  }

  time_t now = time(nullptr);
  bool quiet = net::timeValid() && inQuietHours(now);

  if (!quiet && (int32_t)(millis() - nextLookMs) >= 0) {
    checkForUpdate(false);
    checkFirmware();
  }

  if (!quiet && hasLiveApi() && (pageUses("live") || pageUses("cta") || pageUses("pos")) &&
      (millis() - lastLiveMs > payload->settings.livePollSeconds * 1000UL || !lastLiveMs)) {
    if (pollLive()) liveDirty = true;
  }

  // Without a live API the device asks CTA itself.
  if (!quiet && payload && !hasLiveApi() && payload->settings.ctaKey.length() && pageUses("cta") &&
      (millis() - lastCtaMs > payload->settings.ctaPollSeconds * 1000UL || !lastCtaMs)) {
    lastCtaMs = millis();
    if (cta::poll(payload->settings.ctaKey, payload->settings.ctaMapIds)) liveDirty = true;
  }
  if (!quiet && payload && !hasLiveApi() && payload->settings.posKey.length() && pageUses("pos") &&
      (millis() - lastPosMs > payload->settings.posPollSeconds * 1000UL || !lastPosMs)) {
    if (pollPositions()) liveDirty = true;
  }

  if (payload && page != 0 && millis() - pageChangedMs > payload->settings.pageTimeoutSeconds * 1000UL) {
    page = 0;
    showPage(true);
  }

  if (net::timeValid()) {
    int m = minuteOfDay(now);
    if (m != lastMinute) {
      lastMinute = m;
      readSensors(false);
      if (quiet) {
        wasQuiet = true;
      } else if (wasQuiet) {
        wasQuiet = false;
        showPage(true);  // good morning: clean full refresh
      } else if (payload && now - lastFullRefresh >= (time_t)payload->settings.fullRefreshMinutes * 60) {
        showPage(true);  // periodic full refresh clears e-paper ghosting
      } else {
        liveDirty = true;
      }
    }
  }
  if (liveDirty && !quiet) refreshLive();
  delay(20);
}
