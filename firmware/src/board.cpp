#include "board.h"

#include <Wire.h>
#include <sys/time.h>

#include "config.h"

namespace board {

void begin() {
  pinMode(PIN_LED, OUTPUT);
  led(false);
  pinMode(PIN_BTN_GREEN, INPUT_PULLUP);
  pinMode(PIN_BTN_RIGHT, INPUT_PULLUP);
  pinMode(PIN_BTN_LEFT, INPUT_PULLUP);
  pinMode(PIN_SD_CS, OUTPUT);
  digitalWrite(PIN_SD_CS, HIGH);
  pinMode(PIN_BATT_EN, OUTPUT);
  digitalWrite(PIN_BATT_EN, LOW);
  analogReadResolution(12);
  analogSetPinAttenuation(PIN_BATT_ADC, ADC_11db);
  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL, 100000);
}

void led(bool on) { digitalWrite(PIN_LED, on ? LOW : HIGH); }

static uint8_t crc8(const uint8_t* d, int n) {
  uint8_t crc = 0xFF;
  for (int i = 0; i < n; i++) {
    crc ^= d[i];
    for (int b = 0; b < 8; b++) crc = (crc & 0x80) ? (crc << 1) ^ 0x31 : crc << 1;
  }
  return crc;
}

bool readClimate(float& tempC, float& rh) {
  Wire.beginTransmission(I2C_SHT40);
  Wire.write(0xFD);  // measure, high precision
  if (Wire.endTransmission() != 0) return false;
  delay(10);
  uint8_t b[6];
  if (Wire.requestFrom((int)I2C_SHT40, 6) != 6) return false;
  for (auto& x : b) x = Wire.read();
  if (crc8(b, 2) != b[2] || crc8(b + 3, 2) != b[5]) return false;
  uint16_t t = (b[0] << 8) | b[1], h = (b[3] << 8) | b[4];
  tempC = -45 + 175.0f * t / 65535.0f;
  rh = constrain(-6 + 125.0f * h / 65535.0f, 0.0f, 100.0f);
  return true;
}

int batteryPercent(float* volts) {
  digitalWrite(PIN_BATT_EN, HIGH);
  delay(5);
  uint32_t mv = 0;
  for (int i = 0; i < 8; i++) mv += analogReadMilliVolts(PIN_BATT_ADC);
  digitalWrite(PIN_BATT_EN, LOW);
  float v = mv / 8.0f * 2.0f / 1000.0f;  // 1:2 divider
  if (volts) *volts = v;
  // Li-ion: ~3.30 V empty .. ~4.15 V full (roughly linear in the useful range)
  int pct = (int)lroundf((v - 3.30f) / (4.15f - 3.30f) * 100);
  return constrain(pct, 0, 100);
}

static uint8_t bcd2bin(uint8_t v) { return (v >> 4) * 10 + (v & 0x0F); }
static uint8_t bin2bcd(uint8_t v) { return ((v / 10) << 4) | (v % 10); }

bool rtcRead(time_t& out) {
  Wire.beginTransmission(I2C_PCF8563);
  Wire.write(0x02);
  if (Wire.endTransmission() != 0) return false;
  if (Wire.requestFrom((int)I2C_PCF8563, 7) != 7) return false;
  uint8_t r[7];
  for (auto& x : r) x = Wire.read();
  if (r[0] & 0x80) return false;  // VL: clock integrity not guaranteed
  struct tm tm = {};
  tm.tm_sec = bcd2bin(r[0] & 0x7F);
  tm.tm_min = bcd2bin(r[1] & 0x7F);
  tm.tm_hour = bcd2bin(r[2] & 0x3F);
  tm.tm_mday = bcd2bin(r[3] & 0x3F);
  tm.tm_mon = bcd2bin(r[5] & 0x1F) - 1;
  tm.tm_year = bcd2bin(r[6]) + 100;  // stored as UTC, years since 2000
  // timegm without libc support: interpret as UTC by temporarily clearing TZ effects
  time_t t = mktime(&tm);
  struct tm chk;
  gmtime_r(&t, &chk);
  time_t skew = mktime(&chk) - t;
  out = t - skew;
  return out > 1700000000;
}

void rtcWrite(time_t t) {
  struct tm tm;
  gmtime_r(&t, &tm);
  Wire.beginTransmission(I2C_PCF8563);
  Wire.write(0x02);
  Wire.write(bin2bcd(tm.tm_sec));  // also clears VL
  Wire.write(bin2bcd(tm.tm_min));
  Wire.write(bin2bcd(tm.tm_hour));
  Wire.write(bin2bcd(tm.tm_mday));
  Wire.write(bin2bcd(tm.tm_wday));
  Wire.write(bin2bcd(tm.tm_mon + 1));
  Wire.write(bin2bcd(tm.tm_year - 100));
  Wire.endTransmission();
}

// ---------------------------------------------------------------- buttons
namespace {
struct Btn {
  explicit Btn(int p) : pin(p) {}
  int pin;
  bool down = false;
  uint32_t since = 0;
  bool longFired = false;
};
Btn btns[3] = {Btn(PIN_BTN_GREEN), Btn(PIN_BTN_RIGHT), Btn(PIN_BTN_LEFT)};
}  // namespace

Button pollButtons() {
  uint32_t now = millis();
  for (int i = 0; i < 3; i++) {
    Btn& b = btns[i];
    bool pressed = digitalRead(b.pin) == LOW;
    if (pressed && !b.down) {
      b.down = true;
      b.since = now;
      b.longFired = false;
    } else if (pressed && b.down) {
      if (i == 0 && !b.longFired && now - b.since > 5000) {
        b.longFired = true;
        return GREEN_LONG;
      }
    } else if (!pressed && b.down) {
      b.down = false;
      if (b.longFired || now - b.since < 30) continue;  // long press already handled / bounce
      return i == 0 ? GREEN : i == 1 ? RIGHT : LEFT;
    }
  }
  return NONE;
}

}  // namespace board
