#include "ota.h"

#include <Update.h>
#include <esp_heap_caps.h>
#include <esp_ota_ops.h>
#include <mbedtls/ecdsa.h>
#include <mbedtls/gcm.h>
#include <mbedtls/sha256.h>

#include "firmware_key.h"
#include "net.h"

#ifndef FW_BUILD  // set by version.py: the build's Unix time
#define FW_BUILD 0
#endif

// Don't let the core accept a fresh update at boot by itself: confirm() does, once the new
// firmware has shown it can draw. A crash before that rolls back on the next reset.
extern "C" bool verifyRollbackLater() { return true; }

namespace ota {

static const uint8_t MAGIC[4] = {'K', 'F', 'W', '2'};
static const size_t SIG = 64, NONCE = 12, TAG = 16;

// ECDSA P-256 over SHA-256: was this signed with FIRMWARE_SIGNING_KEY? Only the firmware
// workflow has that key; the display holds just its public half.
static bool signedByFirmwareKey(const uint8_t* msg, size_t len, const uint8_t sig[SIG]) {
  uint8_t hash[32];
  if (mbedtls_sha256_ret(msg, len, hash, 0) != 0) return false;
  mbedtls_ecdsa_context key;
  mbedtls_mpi r, s;
  mbedtls_ecdsa_init(&key);
  mbedtls_mpi_init(&r);
  mbedtls_mpi_init(&s);
  int rc = mbedtls_ecp_group_load(&key.grp, MBEDTLS_ECP_DP_SECP256R1);
  if (rc == 0) rc = mbedtls_ecp_point_read_binary(&key.grp, &key.Q, FIRMWARE_PUBLIC_KEY, sizeof FIRMWARE_PUBLIC_KEY);
  if (rc == 0) rc = mbedtls_mpi_read_binary(&r, sig, 32);
  if (rc == 0) rc = mbedtls_mpi_read_binary(&s, sig + 32, 32);
  if (rc == 0) rc = mbedtls_ecdsa_verify(&key.grp, hash, sizeof hash, &key.Q, &r, &s);
  mbedtls_mpi_free(&r);
  mbedtls_mpi_free(&s);
  mbedtls_ecdsa_free(&key);
  return rc == 0;
}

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

  // "KFW2" | signature[64] | nonce[12] | AES-256-GCM(build u64le | firmware, aad "KFW2") | tag[16]
  // (tools/seal_firmware.py). The signature covers "KFW2" and everything after itself.
  Download fw;
  if (net::get(baseUrl + "firmware.bin", "", fw, 4 * 1024 * 1024) != FetchResult::Ok) {
    if (fw.data) heap_caps_free(fw.data);
    return "download failed: " + fw.error;
  }
  if (fw.len < 4 + SIG + NONCE + 8 + TAG || memcmp(fw.data, MAGIC, 4) != 0) {
    heap_caps_free(fw.data);
    return "rejected: not a signed firmware image";
  }
  // Check the signature first, over the file as published with the signature cut out.
  uint8_t sig[SIG];
  memcpy(sig, fw.data + 4, SIG);
  const uint8_t* body = fw.data + 4 + SIG;  // nonce | ciphertext | tag
  size_t bodyLen = fw.len - 4 - SIG;
  memcpy(fw.data + SIG, MAGIC, 4);           // "KFW2" right before the body: the signed message
  if (!signedByFirmwareKey(fw.data + SIG, 4 + bodyLen, sig)) {
    heap_caps_free(fw.data);
    return "rejected: not signed with your firmware key";
  }
  size_t ctLen = bodyLen - NONCE - TAG;
  auto* plain = (uint8_t*)heap_caps_malloc(ctLen, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!plain) {
    heap_caps_free(fw.data);
    return "out of memory";
  }
  mbedtls_gcm_context gcm;
  mbedtls_gcm_init(&gcm);
  int rc = mbedtls_gcm_setkey(&gcm, MBEDTLS_CIPHER_ID_AES, key, 256);
  if (rc == 0)
    rc = mbedtls_gcm_auth_decrypt(&gcm, ctLen, body, NONCE, MAGIC, 4, fw.data + fw.len - TAG, TAG,
                                  body + NONCE, plain);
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
