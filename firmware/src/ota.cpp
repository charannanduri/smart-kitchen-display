#include "ota.h"

#include <Update.h>
#include <esp_heap_caps.h>
#include <esp_ota_ops.h>
#include <mbedtls/gcm.h>

#include "net.h"

#ifndef FW_BUILD  // set by version.py: the build's Unix time
#define FW_BUILD 0
#endif

// Don't let the core accept a fresh update at boot by itself: confirm() does, once the new
// firmware has shown it can draw. A crash before that rolls back on the next reset.
extern "C" bool verifyRollbackLater() { return true; }

namespace ota {

static const uint8_t MAGIC[4] = {'K', 'F', 'W', '1'};

String update(const String& baseUrl, const uint8_t key[32]) {
  if (!baseUrl.length()) return "off";
  Download ver;
  if (net::get(baseUrl + "firmware.ver", "", ver, 64) != FetchResult::Ok) {
    if (ver.data) heap_caps_free(ver.data);
    return "no version file: " + ver.error;
  }
  String text;
  for (size_t i = 0; i < ver.len; i++) text += (char)ver.data[i];
  heap_caps_free(ver.data);
  uint64_t latest = strtoull(text.c_str(), nullptr, 10);
  if (latest <= (uint64_t)FW_BUILD) return "up to date";

  // "KFW1" | nonce[12] | AES-256-GCM(version as 8 bytes LE + firmware) | tag[16]
  Download fw;
  if (net::get(baseUrl + "firmware.bin", "", fw, 4 * 1024 * 1024) != FetchResult::Ok) {
    if (fw.data) heap_caps_free(fw.data);
    return "download failed: " + fw.error;
  }
  if (fw.len < 4 + 12 + 8 + 16 || memcmp(fw.data, MAGIC, 4) != 0) {
    heap_caps_free(fw.data);
    return "not a firmware image";
  }
  size_t ctLen = fw.len - 4 - 12 - 16;
  auto* plain = (uint8_t*)heap_caps_malloc(ctLen, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!plain) {
    heap_caps_free(fw.data);
    return "out of memory";
  }
  mbedtls_gcm_context gcm;
  mbedtls_gcm_init(&gcm);
  int rc = mbedtls_gcm_setkey(&gcm, MBEDTLS_CIPHER_ID_AES, key, 256);
  if (rc == 0)
    rc = mbedtls_gcm_auth_decrypt(&gcm, ctLen, fw.data + 4, 12, MAGIC, 4, fw.data + fw.len - 16, 16,
                                  fw.data + 16, plain);
  mbedtls_gcm_free(&gcm);
  heap_caps_free(fw.data);
  uint64_t inside = 0;
  if (rc == 0) memcpy(&inside, plain, 8);
  if (rc != 0 || inside != latest) {
    heap_caps_free(plain);
    return rc != 0 ? "rejected: not sealed with this display's key" : "rejected: version mismatch";
  }

  size_t n = ctLen - 8;
  if (!Update.begin(n)) {
    heap_caps_free(plain);
    return String("can't install: ") + Update.errorString();
  }
  for (size_t off = 0; off < n;) {  // in pieces, so other tasks keep running
    size_t chunk = min((size_t)16384, n - off);
    if (Update.write(plain + 8 + off, chunk) != chunk) break;
    off += chunk;
    yield();
  }
  heap_caps_free(plain);
  if (!Update.end(true)) return String("install failed: ") + Update.errorString();
  Serial.printf("ota: installed build %llu, restarting\n", (unsigned long long)latest);
  delay(300);
  ESP.restart();
  return "restarting";
}

void confirm() {
  esp_ota_img_states_t state;
  if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK &&
      state == ESP_OTA_IMG_PENDING_VERIFY) {
    esp_ota_mark_app_valid_cancel_rollback();
    Serial.println("ota: new firmware confirmed");
  }
}

}  // namespace ota
