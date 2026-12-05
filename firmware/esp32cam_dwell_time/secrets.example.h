// Copy this file to secrets.h and fill in your values. Never commit secrets.h.
#pragma once

const char* ssid = "YOUR_WIFI_SSID";          // 2.4 GHz network
const char* password = "YOUR_WIFI_PASSWORD";

const char* SUPABASE_URL = "https://YOUR_PROJECT.supabase.co";
const char* SUPABASE_KEY = "YOUR_SUPABASE_KEY";
const char* BUCKET_NAME = "captured_images";
const char* DEVICE_ID = "00000000-0000-0000-0000-000000000000";  // any UUID

// Used only for the "device online" message at boot
String TELEGRAM_BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN";
String TELEGRAM_CHAT_ID = "YOUR_TELEGRAM_CHAT_ID";
