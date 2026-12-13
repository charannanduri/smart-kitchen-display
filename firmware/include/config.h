// Hardware map for the Seeed reTerminal E1001 and firmware-wide constants.
#pragma once
#include <Arduino.h>

// ---- 7.5" 800x480 monochrome e-paper (GDEY075T7 / UC8179) on SPI
constexpr int PIN_EPD_SCK = 7;
constexpr int PIN_EPD_MOSI = 9;
constexpr int PIN_EPD_CS = 10;
constexpr int PIN_EPD_DC = 11;
constexpr int PIN_EPD_RST = 12;
constexpr int PIN_EPD_BUSY = 13;
constexpr int PIN_SD_CS = 14;        // shares the SPI bus; held high so the card stays off the bus

// ---- Buttons (active low)
constexpr int PIN_BTN_GREEN = 3;     // top: refresh now / hold 5 s for Wi-Fi setup
constexpr int PIN_BTN_RIGHT = 4;     // next page
constexpr int PIN_BTN_LEFT = 5;      // previous page

// ---- Misc
constexpr int PIN_LED = 6;           // active low
constexpr int PIN_BUZZER = 45;
constexpr int PIN_I2C_SDA = 19;
constexpr int PIN_I2C_SCL = 20;
constexpr int PIN_BATT_ADC = 1;
constexpr int PIN_BATT_EN = 21;
constexpr uint8_t I2C_SHT40 = 0x44;
constexpr uint8_t I2C_PCF8563 = 0x51;

// ---- Display geometry
constexpr int EPD_W = 800;
constexpr int EPD_H = 480;
constexpr int FB_STRIDE = EPD_W / 8;
constexpr int FB_SIZE = FB_STRIDE * EPD_H;

// ---- Behaviour defaults (the server's manifest overrides most of these)
constexpr uint32_t DEFAULT_CHECK_S = 300;
constexpr const char* DEFAULT_TZ = "CST6CDT,M3.2.0,M11.1.0";
constexpr const char* SETUP_AP_NAME = "Kitchen-Display-Setup";
constexpr uint32_t STALE_AFTER_S = 90 * 60;   // show "Last update h:mm" after this long without a build
constexpr const char* FW_VERSION = "1.0.0";
