#include "esp_camera.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include "FS.h"
#include "SD_MMC.h"
#include <TelnetStream.h>
#include <WiFiClientSecure.h>
#include "driver/gpio.h"
#include <time.h>

// ===========================================
// KONFIGURASI
// ===========================================
// Credentials live in secrets.h (not committed).
// Copy secrets.example.h to secrets.h and fill in your own values.
#include "secrets.h"

// ===========================================
// PIN KONFIGURASI ESP32-CAM
// ===========================================
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

#define PIR_PIN 13

// ===========================================
// VARIABEL
// ===========================================
unsigned long continuousHighStart = 0;
bool isPreviouslyHigh = false;

unsigned long requiredDuration = 12000;
unsigned long recaptureInterval = 10000;
bool firstCaptured = false;

bool sdCardAvailable = false;
int photoCounter = 0;
String pendingFolder = "/pending";

// ===========================================
// FUNGSI TIMESTAMP & LOGGING
// ===========================================
String getTimeStamp() {
  struct tm timeinfo;
  if (!getLocalTime(&timeinfo, 10)) {
    return "[" + String(millis()/1000) + "s] ";
  }
  char buf[15];
  strftime(buf, sizeof(buf), "[%H:%M:%S] ", &timeinfo);
  return String(buf);
}

void tLog(String message) {
  String out = getTimeStamp() + message;
  Serial.println(out);
  TelnetStream.println(out);
}

// ===========================================
// FUNGSI TELEGRAM
// ===========================================
void sendTelegramText(String message) {
  if (WiFi.status() != WL_CONNECTED) return;
  WiFiClientSecure client;
  client.setInsecure();
  HTTPClient http;
  String url = "https://api.telegram.org/bot" + TELEGRAM_BOT_TOKEN + "/sendMessage";
  http.begin(client, url);
  http.addHeader("Content-Type", "application/json");
  message.replace("\"", "\\\"");
  message.replace("\n", "\\n");
  String jsonBody = "{\"chat_id\":\"" + TELEGRAM_CHAT_ID + "\",\"text\":\"" + message + "\"}";
  int httpCode = http.POST(jsonBody);
  http.end();
  client.stop();
  tLog("Telegram Code: " + String(httpCode));
}

// ===========================================
// SETUP SD CARD
// ===========================================
bool setupSDCard() {
  tLog("[SD] Memberikan waktu SD Card untuk booting...");
  delay(500);
  tLog("[SD] Mencoba menyambungkan SD Card...");
  if (!SD_MMC.begin("/sdcard", true)) {
    tLog("[SD] Coba ke-1 gagal. Mencoba ulang dalam 1 detik...");
    delay(1000);
    if (!SD_MMC.begin("/sdcard", true)) {
      tLog("[SD] SD Card Mount GAGAL TOTAL. Lewati...");
      return false;
    }
  }
  uint8_t cardType = SD_MMC.cardType();
  if (cardType == CARD_NONE) {
    tLog("[SD] SD Card tidak terdeteksi secara fisik.");
    return false;
  }
  if (!SD_MMC.exists(pendingFolder)) {
    SD_MMC.mkdir(pendingFolder);
  }
  tLog("[SD] SD Card Mount BERHASIL (1-Bit Mode)!");
  return true;
}

// ===========================================
// SETUP KAMERA
// ===========================================
void setupCamera() {
  camera_config_t config;
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;
  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;
  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;
  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;
  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk = XCLK_GPIO_NUM;
  config.pin_pclk = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href = HREF_GPIO_NUM;
  config.pin_sscb_sda = SIOD_GPIO_NUM;
  config.pin_sscb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.grab_mode = CAMERA_GRAB_LATEST;

  if (psramFound()) {
    config.frame_size = FRAMESIZE_VGA;
    config.jpeg_quality = 10;
    config.fb_count = 2;
  } else {
    config.frame_size = FRAMESIZE_SVGA;
    config.jpeg_quality = 12;
    config.fb_count = 1;
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    tLog("[CAM] Init gagal: " + String(err));
  } else {
    tLog("[CAM] Init berhasil");
  }
}

// ===========================================
// SETUP WIFI
// ===========================================
bool setupWiFi() {
  tLog("[WIFI] Menghubungkan ke " + String(ssid) + "...");
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.begin(ssid, password);

  int wifiTimeout = 0;
  while (WiFi.status() != WL_CONNECTED && wifiTimeout < 60) {
    delay(500);
    Serial.print(".");
    wifiTimeout++;
  }
  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {
    tLog("[WIFI] OK. IP: " + WiFi.localIP().toString());
    tLog("[WIFI] RSSI: " + String(WiFi.RSSI()) + " dBm");
    configTime(7 * 3600, 0, "pool.ntp.org", "time.nist.gov");
    return true;
  } else {
    tLog("[WIFI] GAGAL. Status: " + String(WiFi.status()));
    return false;
  }
}

// ===========================================
// GENERATE FILENAME
// ===========================================
String generateFilename() {
  unsigned long ms = millis();
  photoCounter++;
  return String(DEVICE_ID) + "/" + String(ms) + "_" + String(photoCounter) + ".jpg";
}

// ===========================================
// UPLOAD KE SUPABASE — MANUAL CHUNKED POST, RETRY 3x
// ===========================================
// HTTPClient bawaan tidak stabil untuk payload gambar besar (>14 KB) pada
// memori ESP32, sehingga request HTTP ditulis manual lewat WiFiClientSecure
// dan body gambar dikirim bertahap dalam potongan 2 KB.
const size_t UPLOAD_CHUNK_SIZE = 2048;

String supabaseHost() {
  String host = String(SUPABASE_URL);
  host.replace("https://", "");
  host.replace("http://", "");
  int slash = host.indexOf('/');
  if (slash >= 0) host = host.substring(0, slash);
  return host;
}

bool uploadToSupabase(uint8_t* imageData, size_t imageLen, String filename) {
  if (WiFi.status() != WL_CONNECTED || imageData == NULL || imageLen == 0) return false;

  String host = supabaseHost();
  String path = "/storage/v1/object/" + String(BUCKET_NAME) + "/" + filename;

  for (int attempt = 1; attempt <= 3; attempt++) {
    tLog("[UPLOAD] Percobaan ke-" + String(attempt) +
         " | Heap: " + String(ESP.getFreeHeap()) +
         " | MaxBlock: " + String(ESP.getMaxAllocHeap()));

    // Jika heap terlalu kecil untuk TLS handshake, tunggu dulu
    if (ESP.getMaxAllocHeap() < 30000) {
      tLog("[UPLOAD] Heap rendah (" + String(ESP.getMaxAllocHeap()) + "). Tunggu 3 detik...");
      delay(3000);
    }

    WiFiClientSecure client;
    client.setInsecure();
    client.setTimeout(15); // detik

    if (!client.connect(host.c_str(), 443)) {
      tLog("[UPLOAD] Koneksi TLS gagal pada percobaan ke-" + String(attempt));
      client.stop();
      delay(2000);
      continue;
    }

    // Header request ditulis manual
    client.print("POST " + path + " HTTP/1.1\r\n");
    client.print("Host: " + host + "\r\n");
    client.print("Authorization: Bearer " + String(SUPABASE_KEY) + "\r\n");
    client.print("apikey: " + String(SUPABASE_KEY) + "\r\n");
    client.print("Content-Type: image/jpeg\r\n");
    client.print("x-upsert: true\r\n");
    client.print("Content-Length: " + String(imageLen) + "\r\n");
    client.print("Connection: close\r\n\r\n");

    // Body gambar dikirim per potongan 2 KB
    size_t sent = 0;
    while (sent < imageLen) {
      size_t n = imageLen - sent;
      if (n > UPLOAD_CHUNK_SIZE) n = UPLOAD_CHUNK_SIZE;
      size_t written = client.write(imageData + sent, n);
      if (written == 0) break;
      sent += written;
    }

    int httpCode = -1;
    if (sent == imageLen) {
      // Tunggu baris status, contoh: "HTTP/1.1 200 OK"
      unsigned long waitStart = millis();
      while (client.connected() && !client.available() && millis() - waitStart < 20000) {
        delay(10);
      }
      String statusLine = client.readStringUntil('\n');
      if (statusLine.startsWith("HTTP/") && statusLine.length() >= 12) {
        httpCode = statusLine.substring(9, 12).toInt();
      }
    } else {
      tLog("[UPLOAD] Terkirim " + String(sent) + "/" + String(imageLen) + " byte, koneksi putus");
    }

    tLog("[UPLOAD] Code: " + String(httpCode));
    client.stop();
    delay(200); // beri jeda setelah koneksi ditutup

    if (httpCode == 200 || httpCode == 201) {
      return true;
    }

    tLog("[UPLOAD] Gagal (code " + String(httpCode) + "). Tunggu 3 detik sebelum retry...");
    delay(3000);
  }

  tLog("[UPLOAD] Semua percobaan gagal.");
  return false;
}

// ===========================================
// INSERT PENDING IMAGE — DENGAN RETRY 3x
// ===========================================
bool insertPendingImage(String imagePath) {
  if (WiFi.status() != WL_CONNECTED) return false;

  for (int attempt = 1; attempt <= 3; attempt++) {
    WiFiClientSecure client;
    client.setInsecure();
    client.setTimeout(15);

    HTTPClient http;
    String insertUrl = String(SUPABASE_URL) + "/rest/v1/pending_images";
    String jsonBody = "{\"device_id\":\"" + String(DEVICE_ID) +
                      "\",\"image_path\":\"" + imagePath +
                      "\",\"status\":\"pending\"}";

    if (!http.begin(client, insertUrl)) {
      http.end();
      client.stop();
      delay(2000);
      continue;
    }

    http.addHeader("Authorization", "Bearer " + String(SUPABASE_KEY));
    http.addHeader("apikey", SUPABASE_KEY);
    http.addHeader("Content-Type", "application/json");
    http.addHeader("Connection", "close");
    http.setTimeout(15000);

    int httpCode = http.POST(jsonBody);
    tLog("[DB] Code: " + String(httpCode));

    http.end();
    client.stop();
    delay(200);

    if (httpCode == 200 || httpCode == 201) {
      return true;
    }

    delay(2000);
  }

  tLog("[DB] Semua percobaan insert gagal.");
  return false;
}

// ===========================================
// SAVE PHOTO KE SD
// ===========================================
void savePhotoToSD(uint8_t* imageData, size_t imageLen) {
  if (!sdCardAvailable) return;
  String path = pendingFolder + "/" + String(millis()) + ".jpg";
  File file = SD_MMC.open(path, FILE_WRITE);
  if (file) {
    file.write(imageData, imageLen);
    file.close();
    tLog("[SD] Foto disimpan ke SD: " + path);
  } else {
    tLog("[SD] Gagal buka file untuk simpan");
  }
}

// ===========================================
// RETRY PENDING DARI SD
// ===========================================
void retryPendingFromSD() {
  if (!sdCardAvailable || WiFi.status() != WL_CONNECTED) return;
  File root = SD_MMC.open(pendingFolder);
  if (!root || !root.isDirectory()) return;

  File file = root.openNextFile();
  while (file) {
    if (!file.isDirectory()) {
      size_t fileSize = file.size();
      uint8_t* buf = (uint8_t*)malloc(fileSize);
      if (buf) {
        file.read(buf, fileSize);
        String filename = generateFilename();
        if (uploadToSupabase(buf, fileSize, filename) && insertPendingImage(filename)) {
          tLog("[SD] Retry berhasil: " + String(file.name()));
          SD_MMC.remove(String(pendingFolder + "/" + file.name()));
        } else {
          tLog("[SD] Retry gagal: " + String(file.name()));
        }
        free(buf);
      } else {
        tLog("[SD] malloc gagal saat retry");
      }
    }
    file = root.openNextFile();
  }
}

// ===========================================
// CAPTURE DAN UPLOAD
// ===========================================
void captureAndUpload() {
  // Beri jeda agar heap recover sebelum TLS handshake
  delay(500);

  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) {
    tLog("[CAM] Gagal ambil foto!");
    return;
  }

  tLog("[CAM] Foto diambil: " + String(fb->len) + " bytes");

  if (WiFi.status() == WL_CONNECTED) {
    String filename = generateFilename();
    tLog("[UPLOAD] Mengupload ke Supabase...");

    bool uploadOK = uploadToSupabase(fb->buf, fb->len, filename);
    bool dbOK = false;

    if (uploadOK) {
      dbOK = insertPendingImage(filename);
    }

    if (uploadOK && dbOK) {
      tLog("[UPLOAD] Upload sukses!");
    } else {
      tLog("[UPLOAD] Upload gagal. Simpan ke SD.");
      savePhotoToSD(fb->buf, fb->len);
    }
  } else {
    tLog("[OFFLINE] WiFi mati. Simpan ke SD.");
    savePhotoToSD(fb->buf, fb->len);
  }

  esp_camera_fb_return(fb);
}

// ===========================================
// SETUP
// ===========================================
void setup() {
  Serial.begin(115200);
  delay(1000);

  Serial.println();
  Serial.println("================================");
  Serial.println("ESP32-CAM Booting...");
  Serial.println("================================");

  sdCardAvailable = setupSDCard();

  gpio_reset_pin(GPIO_NUM_13);
  pinMode(PIR_PIN, INPUT);
  tLog("[PIR] GPIO 13 di-reset dan siap sebagai input");

  setupCamera();
  delay(1000);

  bool wifiOK = setupWiFi();

  if (wifiOK) {
    TelnetStream.begin();
    tLog("[TELNET] Aktif");
    String currentIP = WiFi.localIP().toString();
    String ipMessage = "ALAT ESP32 AKTIF!\nWiFi: " + String(ssid) +
                       "\nIP: " + currentIP +
                       "\nRSSI: " + String(WiFi.RSSI()) + " dBm" +
                       "\n\nKetik 'telnet " + currentIP + "' di CMD untuk monitoring.";
    sendTelegramText(ipMessage);
  }

  // Warm-up 60 detik sesuai datasheet HC-SR501 agar elemen pyroelectric
  // menyesuaikan diri dengan kondisi termal dan tidak memicu false trigger.
  const int PIR_WARMUP_SECONDS = 60;
  tLog("[SYSTEM] Warm-up sensor PIR selama " + String(PIR_WARMUP_SECONDS) + " detik...");
  for (int i = PIR_WARMUP_SECONDS; i > 0; i--) {
    if (i % 10 == 0 || i <= 5) {
      tLog("Sensor aktif dalam: " + String(i) + " detik");
    }
    delay(1000);
  }

  isPreviouslyHigh = false;
  continuousHighStart = millis();
  firstCaptured = false;
  requiredDuration = 12000;

  tLog("[READY] Sistem pengamanan AKTIF!");
}

// ===========================================
// LOOP
// ===========================================
void loop() {
  unsigned long currentTime = millis();
  bool pirCurrentlyHigh = digitalRead(PIR_PIN) == HIGH;
  static int lastSecondPrinted = 0;

  if (pirCurrentlyHigh) {
    if (!isPreviouslyHigh) {
      continuousHighStart = currentTime;
      isPreviouslyHigh = true;
      lastSecondPrinted = 0;
      String statusMsg = firstCaptured ?
        "Menghitung 10 detik (Recapture)..." :
        "Menghitung 12 detik (Dwell Time)...";
      tLog("[PIR] Gerakan dimulai. " + statusMsg);
    } else {
      unsigned long duration = currentTime - continuousHighStart;
      int currentSecond = duration / 1000;

      if (currentSecond > lastSecondPrinted && currentSecond < (int)(requiredDuration / 1000)) {
        tLog("[PIR] " + String(currentSecond) + "s...");
        lastSecondPrinted = currentSecond;
      }

      if (duration >= requiredDuration) {
        if (!firstCaptured) {
          tLog("[PIR] 12 DETIK TERCAPAI! Loitering Terdeteksi!");
          captureAndUpload();
          firstCaptured = true;
          continuousHighStart = millis();
          requiredDuration = recaptureInterval;
          lastSecondPrinted = 0;
        } else {
          tLog("[PIR] 10 DETIK BERLALU! Melakukan Recapture!");
          captureAndUpload();
          continuousHighStart = millis();
          lastSecondPrinted = 0;
        }
      }
    }
  } else {
    if (isPreviouslyHigh) {
      unsigned long duration = currentTime - continuousHighStart;
      tLog("[PIR] Gerakan hilang setelah " + String(duration / 1000) + " detik. (Aktivitas Normal)");
      isPreviouslyHigh = false;
      continuousHighStart = 0;
      lastSecondPrinted = 0;
      firstCaptured = false;
      requiredDuration = 12000;
    }
  }

  // Retry SD setiap 30 detik
  static unsigned long lastRetry = 0;
  if (sdCardAvailable && WiFi.status() == WL_CONNECTED && (currentTime - lastRetry > 30000)) {
    retryPendingFromSD();
    lastRetry = currentTime;
  }

  // Reconnect WiFi setiap 30 detik jika putus
  static unsigned long lastReconnect = 0;
  static bool isReconnecting = false;

  if (WiFi.status() != WL_CONNECTED) {
    if (!isReconnecting && (currentTime - lastReconnect > 30000)) {
      tLog("[WIFI] Koneksi terputus. RSSI terakhir: " + String(WiFi.RSSI()) + " dBm. Reconnecting...");
      WiFi.disconnect(true);
      delay(500);
      WiFi.begin(ssid, password);
      isReconnecting = true;
      lastReconnect = currentTime;
    } else if (isReconnecting && (currentTime - lastReconnect > 30000)) {
      tLog("[WIFI] Gagal reconnect. Akan coba lagi...");
      isReconnecting = false;
    }
  } else {
    if (isReconnecting) {
      tLog("[WIFI] Tersambung kembali! IP: " + WiFi.localIP().toString() +
           " | RSSI: " + String(WiFi.RSSI()) + " dBm");
      isReconnecting = false;
    }
  }

  delay(100);
}
