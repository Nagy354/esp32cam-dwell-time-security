# ESP32-CAM Dwell-Time Warehouse Security

*Built October 2025 – July 2026 as my final project · published December 2026*

Final project (Proyek Akhir), D4 Teknologi Rekayasa Komputer, Sekolah Vokasi IPB University, 2026.
**Implementasi Logika Dwell Time pada ESP32-CAM untuk Reduksi Alarm Palsu pada Sistem Keamanan Gudang Berbasis Edge-Cloud**
Author: Elegan Basyaton Fiihudan · Supervisor: Lathifunnisa Fathonah, S.ST., M.T.

A hybrid edge-cloud prototype that cuts false alarms from PIR motion sensors.
A plain PIR alarm fires for anyone walking past. This system only alerts when
someone **stays** in the area (loitering) **and** a camera confirms it is a person.

![Telegram alert with the annotated, timestamped photo](docs/images/telegram-alert.jpg)

## How it works

Three filter layers, each removing a different kind of false alarm:

1. **Mounting geometry.** The device sits at 2.25 m, tilted 15° down, so the PIR
   zone covers human body height and small animals don't trigger it.
2. **Dwell time on the edge (ESP32-CAM).** The firmware only takes a photo after
   the PIR has stayed HIGH for **12 seconds**. People passing through reset the
   timer and nothing is sent. While the person stays, it re-captures every 10 s.
3. **Visual check in the cloud (YOLOv8n).** A Python service polls Supabase every
   5 s, runs YOLOv8n on new photos, and only sends a Telegram alert when a
   `person` is detected with confidence > 0.5. Rejected photos are kept for audit.

![System architecture](docs/images/architecture.jpg)

<details>
<summary>Dwell-time logic in the firmware (flowchart)</summary>

![Dwell-time flowchart](docs/images/dwell-time-flowchart.jpg)

</details>

On boot the PIR gets a 60 s warm-up (per the HC-SR501 datasheet) before the
system arms. Photos (VGA) are uploaded with a manual chunked HTTPS POST in 2 KB
pieces, because the stock HTTPClient was unstable for image payloads on the
ESP32's limited memory. If WiFi drops, photos are saved to the microSD card and
retried every 30 s; WiFi also reconnects every 30 s.

## Results (controlled testing, 4 time-of-day sessions)

| Metric | Result |
|---|---|
| Non-loitering trials, alarms withheld | **100%**: 0 false alarms in 50 trials (40 walk-through, 5 animal, 5 non-human object); the PIR triggered 71 times, none became an alarm |
| Loitering detected, one person (> 12 s) | 17 / 40 overall: morning 10/10, afternoon 6/10, midday 1/10, night 0/10 |
| Loitering detected, two people together | 5 / 5 |
| Overall, all scenarios | 72 / 95 trials correct (75.8%) |
| YOLOv8n accuracy, morning / afternoon / midday | 91.6% / 100% / 100% |
| YOLOv8n true-negative rate (no person) | 100% (21 photos) |
| YOLOv8n inference time (CPU) | ~295 ms average |
| Cloud processing, download → Telegram sent | ~3.0 s average |
| End-to-end latency, dwell met → Telegram | 7–35 s (upload from ESP32 is the bottleneck, avg 13.1 s) |
| SD-card fail-safe save + re-upload | 3/3 and 3/3 |

**Known limitations:** night detection failed (0%) because the onboard flash LED
is too weak for the OV2640; direct midday sun overheated the board and broke
uploads; PIR output flickers under heat, which can reset the dwell timer.

## Repository layout

| Path | What it is |
|---|---|
| `firmware/esp32cam_dwell_time/` | Arduino (C++) firmware: dwell-time state machine, capture, upload, SD fail-safe |
| `cloud/processor.py` | Polling service: YOLOv8n validation, watermark, logging, Telegram alerts |
| `tools/simulator_esp32.py` | Simulates the edge device (no dependencies) to demo the real cloud pipeline without hardware |
| `supabase/schema.sql` | Tables used by the system |

## Hardware

ESP32-CAM (AI Thinker, OV2640) · HC-SR501 PIR on GPIO 13 · 18650 battery + TP4056 + MT3608 (5 V) ·
microSD · 1000 µF capacitor on the supply · 10 kΩ resistor for SD stability · 3D-printed PLA case.

PIR settings: sensitivity calibrated to ~2.75 m, time delay at minimum, jumper on **H** (repeatable trigger).

![Prototype: inside and assembled](docs/images/prototype.jpg)

![Case designed in Fusion 360](docs/images/case-design-fusion360.jpg)

## Setup

1. **Supabase:** create a project, run `supabase/schema.sql`, and create a public bucket `captured_images`.
2. **Firmware:** copy `secrets.example.h` to `secrets.h`, fill it in, and flash with Arduino IDE
   (board: AI Thinker ESP32-CAM; needs the `TelnetStream` library).
3. **Cloud:** on an Ubuntu server:
   ```
   cd cloud
   pip install -r requirements.txt
   cp .env.example .env    # fill in your keys
   python processor.py
   ```
4. **Demo without hardware:** `python tools/simulator_esp32.py --init`, fill in `.env`, then
   `python tools/simulator_esp32.py photo.jpg`.

> Security note: the prototype used the Supabase `service_role` key on the device.
> For real deployments, give the device an `anon` key with a Row Level Security
> policy that only allows inserts into `pending_images`, and keep `service_role` on the server.

## Dashboard

The web dashboard was built as the **keamanan** module of a shared Synergy IoT
platform maintained by [M Zufar Natsir](https://github.com/zufar1228):

![Security dashboard](docs/images/dashboard.jpg)

- Frontend (Next.js): [`synergy-frontend/features/keamanan`](https://github.com/zufar1228/synergy-frontend/tree/main/features/keamanan)
- Backend: [`synergy-backend/src/features/keamanan`](https://github.com/zufar1228/synergy-backend/tree/main/src/features/keamanan)

---

Figures are taken from the final project report (IPB University, 2026).
