#pragma once
#include <Arduino.h>
#include <time.h>

namespace board {
void begin();
void led(bool on);

// SHT40 indoor climate. Returns false if the sensor didn't answer.
bool readClimate(float& tempC, float& rh);

// Battery percentage (0..100) estimated from the cell voltage, and the voltage itself.
int batteryPercent(float* volts = nullptr);

// PCF8563 real-time clock (keeps time across reboots without Wi-Fi).
bool rtcRead(time_t& out);
void rtcWrite(time_t t);

// Buttons
enum Button : uint8_t { NONE = 0, GREEN, RIGHT, LEFT, GREEN_LONG };
Button pollButtons();  // call often; returns an event once per press
}  // namespace board
