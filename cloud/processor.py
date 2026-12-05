import os
import time
import requests
from datetime import datetime, timedelta
from PIL import Image, ImageDraw, ImageFont
import io
import torch

from ultralytics import YOLO
from supabase import create_client, Client

# -----------------------------------------------------------------
# KONFIGURASI
# -----------------------------------------------------------------
device = "cuda" if torch.cuda.is_available() else "cpu"
print(f"Device: {device.upper()}")

# Credentials come from environment variables or a .env file (see .env.example).
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]  # service_role key: server only
BUCKET_NAME = os.environ.get("BUCKET_NAME", "captured_images")

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

# Peta pengenal perangkat ke lokasi pemasangan.
# Operator tidak perlu menghafal UUID; yang ditampilkan adalah nama lokasi.
LOKASI_PERANGKAT = {
    "00000000-0000-0000-0000-000000000000": "Tangerang - Lantai 1",  # replace with your DEVICE_ID,
}
LOKASI_TIDAK_DIKENAL = "Lokasi belum terdaftar"


def nama_lokasi(device_id):
    """Kembalikan nama lokasi untuk sebuah device_id."""
    if not device_id:
        return LOKASI_TIDAK_DIKENAL
    return LOKASI_PERANGKAT.get(device_id, LOKASI_TIDAK_DIKENAL)


def waktu_wib(fmt='%d-%m-%Y %H:%M:%S'):
    """Waktu Jakarta (UTC+7). Server DigitalOcean tidak berjalan pada zona waktu WIB,
    sehingga konversi dilakukan manual agar notifikasi dan watermark foto selalu sama."""
    return (datetime.utcnow() + timedelta(hours=7)).strftime(fmt)

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
print("Supabase connected successfully")

# -----------------------------------------------------------------
# LOAD MODEL
# -----------------------------------------------------------------
print("Loading YOLO...")
detection_model = YOLO('yolov8n.pt')
print("YOLO loaded successfully")

# -----------------------------------------------------------------
# TELEGRAM NOTIFICATION
# -----------------------------------------------------------------
def send_telegram_notification(image_url, detections, device_id):
    person_count = len(detections)
    avg_confidence = sum(d['confidence'] for d in detections) / person_count

    det_text = ""
    for i, det in enumerate(detections, 1):
        det_text += f"  Orang {i}: keyakinan {int(det['confidence']*100)}%\n"

    message = f"""<b>DETEKSI LOITERING!</b>

<b>Lokasi:</b> {nama_lokasi(device_id)}
<b>Waktu:</b> {waktu_wib()} WIB
<b>Jumlah Orang:</b> {person_count}
<b>Tingkat Keyakinan Rata-rata:</b> {int(avg_confidence*100)}%
<i>Tingkat keyakinan menyatakan kemungkinan objek yang terdeteksi benar-benar manusia.</i>

<b>Detail Deteksi:</b>
{det_text}
<a href="{image_url}">Lihat Foto</a>
"""
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "photo": image_url,
            "caption": message,
            "parse_mode": "HTML"
        }
        response = requests.post(url, data=payload, timeout=10)
        if response.status_code == 200:
            print("Telegram notification sent successfully")
        else:
            print(f"Telegram error: {response.text}")
    except Exception as e:
        print(f"Telegram failed: {e}")

# -----------------------------------------------------------------
# PROCESS IMAGE
# -----------------------------------------------------------------
def process_image_bytes(image_bytes, image_id, device_id):
    total_start = time.time()

    # --- Buka gambar ---
    try:
        full_image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    except Exception as e:
        print(f"Failed to open image: {e}")
        return False

    # --- Inferensi YOLOv8n ---
    t_infer_start = time.time()
    results = detection_model(full_image, device=device, verbose=False)
    t_infer = time.time() - t_infer_start
    print(f"  [LATENSI] Inferensi YOLOv8n : {t_infer*1000:.0f} ms")

    all_detections = []
    other_objects = []  # Simpan objek non-manusia untuk logging

    for r in results:
        for box in r.boxes:
            class_name = detection_model.names[int(box.cls[0])]
            confidence = round(float(box.conf[0]), 2)

            if class_name == 'person' and confidence > 0.5:
                x1, y1, x2, y2 = [int(c) for c in box.xyxy[0].tolist()]
                all_detections.append({
                    "box": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
                    "confidence": confidence
                })
                print(f"  Person detected! Confidence: {confidence}")
            elif confidence > 0.3:
                other_objects.append(f"{class_name}({int(confidence*100)}%)")
                print(f"  Non-human object: {class_name} ({confidence})")

    if all_detections:
        # --- Tambahkan Watermark Timestamp (Waktu Jakarta) ---
        try:
            draw = ImageDraw.Draw(full_image)
            # Waktu Jakarta (UTC+7)
            jkt_time = waktu_wib('%Y-%m-%d %H:%M:%S') + ' WIB'
            
            try:
                # Coba pakai Arial (Windows) atau DejaVu (Linux)
                if os.name == 'nt':
                    font = ImageFont.truetype("arial.ttf", 20)
                else:
                    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 20)
            except IOError:
                font = ImageFont.load_default()

            if hasattr(draw, "textbbox"):
                bbox = draw.textbbox((0, 0), jkt_time, font=font)
                text_w = bbox[2] - bbox[0]
                text_h = bbox[3] - bbox[1]
            else:
                text_w, text_h = draw.textsize(jkt_time, font=font)

            img_w, img_h = full_image.size
            x = img_w - text_w - 15
            y = img_h - text_h - 15

            # Gambar bayangan (shadow) hitam agar teks putih selalu terbaca
            draw.text((x+2, y+2), jkt_time, font=font, fill=(0, 0, 0))
            draw.text((x, y), jkt_time, font=font, fill=(255, 255, 255))
        except Exception as e:
            print(f"Gagal menambahkan watermark: {e}")

        # Simpan gambar yang sudah diproses
        jkt_filename = waktu_wib('%Y%m%d_%H%M%S')
        filename = f"processed/{device_id}/{jkt_filename}.jpg"
        output = io.BytesIO()
        full_image.save(output, format='JPEG', quality=85)

        # --- Upload gambar ke Supabase Storage ---
        t_upload_start = time.time()
        try:
            supabase.storage.from_(BUCKET_NAME).upload(
                file=output.getvalue(),
                path=filename,
                file_options={"content-type": "image/jpeg"}
            )
            image_url = supabase.storage.from_(BUCKET_NAME).get_public_url(filename)
        except Exception as e:
            print(f"Upload failed: {e}")
            image_url = None
        t_upload = time.time() - t_upload_start
        print(f"  [LATENSI] Upload Supabase Storage : {t_upload*1000:.0f} ms")

        # --- Insert ke database ---
        t_db_start = time.time()
        db_data = {
            "device_id": device_id,
            "image_url": image_url,
            "person_count": len(all_detections),
            "confidence": all_detections[0].get("confidence")
        }
        try:
            supabase.table('keamanan_logs').insert(db_data).execute()
            print("Log saved to database")
        except Exception as e:
            print(f"Database error: {e}")
        t_db = time.time() - t_db_start
        print(f"  [LATENSI] Insert database      : {t_db*1000:.0f} ms")

        # --- Kirim notifikasi Telegram ---
        if image_url:
            t_tele_start = time.time()
            send_telegram_notification(image_url, all_detections, device_id)
            t_tele = time.time() - t_tele_start
            print(f"  [LATENSI] Notifikasi Telegram  : {t_tele*1000:.0f} ms")

        # --- Ringkasan total ---
        t_total = time.time() - total_start
        print(f"  ----------------------------------------")
        print(f"  [LATENSI] TOTAL CLOUD PROCESSING : {t_total:.1f}s")
        print(f"  ----------------------------------------")
        return True

    # --- Tidak ada manusia: simpan ke rejected_detections ---
    detected_label = ", ".join(other_objects) if other_objects else "none"
    print(f"  YOLO: Tidak ada manusia. Objek terdeteksi: [{detected_label}]")

    # Upload foto asli ke folder rejected/ sebagai bukti
    try:
        jkt_now = waktu_wib('%Y%m%d_%H%M%S')
        rej_filename = f"rejected/{device_id}/{jkt_now}.jpg"
        rej_output = io.BytesIO()
        full_image.save(rej_output, format='JPEG', quality=85)

        supabase.storage.from_(BUCKET_NAME).upload(
            file=rej_output.getvalue(),
            path=rej_filename,
            file_options={"content-type": "image/jpeg"}
        )
        rej_image_url = supabase.storage.from_(BUCKET_NAME).get_public_url(rej_filename)

        supabase.table('rejected_detections').insert({
            "device_id": device_id,
            "image_url": rej_image_url,
            "detected_objects": detected_label,
            "object_count": len(other_objects)
        }).execute()
        print(f"  Rejected detection saved: {detected_label}")
    except Exception as e:
        print(f"  Gagal menyimpan rejected detection: {e}")

    t_total = time.time() - total_start
    print(f"  [LATENSI] TOTAL (rejected) : {t_total:.1f}s")
    return False

# -----------------------------------------------------------------
# POLLING
# -----------------------------------------------------------------
def poll_supabase_and_process(poll_interval=5):
    print("=" * 60)
    print("AI PIPELINE CLOUD RUNNING (YOLO ONLY)")
    print("=" * 60)

    while True:
        try:
            resp = supabase.table('pending_images') \
                .select('id, device_id, image_path') \
                .eq('status', 'pending') \
                .limit(1) \
                .execute()

            if resp and resp.data:
                for item in resp.data:
                    image_id = item.get('id')
                    device_id = item.get('device_id')
                    image_path = item.get('image_path')
                    print(f"\nMemproses Gambar Baru...")

                    # --- Download gambar dari Supabase ---
                    t_dl_start = time.time()
                    try:
                        image_bytes = supabase.storage.from_(BUCKET_NAME).download(image_path)
                        t_dl = time.time() - t_dl_start
                        print(f"  [LATENSI] Download dari Supabase : {t_dl*1000:.0f} ms")

                        process_image_bytes(image_bytes, image_id, device_id)

                        supabase.table('pending_images') \
                            .update({'status': 'processed'}) \
                            .eq('id', image_id) \
                            .execute()
                    except Exception as e:
                        print(f"Error: {e}")
                        supabase.table('pending_images') \
                            .update({'status': 'failed'}) \
                            .eq('id', image_id) \
                            .execute()
        except Exception:
            pass

        time.sleep(poll_interval)

if __name__ == "__main__":
    poll_supabase_and_process(poll_interval=5)
