// Copy to secrets.h (or run `python tools/provision.py`, which writes it from your .env).
// secrets.h is git-ignored: it holds the key that decrypts your dashboard.
#pragma once

// Where the device downloads its frames. GitHub Pages, or a local `kitchen serve`:
//   "https://<user>.github.io/<repo>/display.bin"
//   "http://192.168.1.20:8765/display.bin"
#define FRAME_URL "https://example.github.io/kitchen-display/display.bin"

// 64 hex characters; must match the DISPLAY_KEY secret used by the server.
#define DISPLAY_KEY_HEX "0000000000000000000000000000000000000000000000000000000000000000"

// Optional. Leave empty to set Wi-Fi from your phone: the display opens a
// "Kitchen-Display-Setup" hotspot on first boot (or when the green button is held 5 s).
#define WIFI_SSID ""
#define WIFI_PASSWORD ""
