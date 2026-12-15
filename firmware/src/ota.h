// Over-the-air updates. .github/workflows/firmware.yml builds the firmware on every
// change, encrypts it with DISPLAY_KEY (tools/seal_firmware.py) and publishes it; the
// display checks now and then, and installs only a newer build sealed with its own key.
#pragma once
#include <Arduino.h>

namespace ota {
// If `baseUrl`firmware.ver names a newer build, download firmware.bin, check it, install
// it and restart. Otherwise returns why not ("up to date", or what went wrong).
String update(const String& baseUrl, const uint8_t key[32]);
// The new firmware has drawn a frame: keep it. Until then, a reset rolls back to the old one.
void confirm();
}  // namespace ota
