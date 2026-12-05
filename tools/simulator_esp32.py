#!/usr/bin/env python3
"""
Simulator ESP32-CAM  ->  Supabase  ->  pipeline AI (DigitalOcean)
=================================================================
TANPA DEPENDENSI. Hanya butuh Python 3.7+ bawaan — tidak perlu pip install apa pun.

Meniru persis apa yang dilakukan perangkat Edge saat dwell time terpenuhi:
  1. menghitung dwell time 12 detik
  2. mengunggah foto ke Supabase Storage
  3. menyisipkan baris ke tabel pending_images (status = pending)
  4. menunggu processor.py di DigitalOcean mengambil dan memprosesnya
  5. melaporkan jalur mana yang diambil: keamanan_logs (alarm) / rejected_detections (ditahan)

Dipakai untuk sidang ONLINE, ketika perangkat fisik tidak bisa diperagakan.
Yang disimulasikan HANYA perangkat Edge. Supabase, DigitalOcean, YOLOv8n,
dan Telegram yang berjalan sesudahnya adalah sistem asli.

CARA PAKAI
----------
    python simulator_esp32.py --init                  # buat berkas .env kosong
    python simulator_esp32.py --check                 # uji koneksi, tidak menulis data
    python simulator_esp32.py --inspect               # tampilkan kolom tabel
    python simulator_esp32.py foto_manusia.jpg        # demo lengkap + hitung mundur 12 detik
    python simulator_esp32.py foto_mobil.jpg --skip-dwell   # tanpa hitung mundur

    --insecure   lewati verifikasi sertifikat HTTPS (hanya kalau jaringan kampus
                 memakai proxy yang menyadap SSL — jangan dipakai kalau tidak perlu)
"""

import argparse
import json
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

# ----------------------------------------------------------------------------- konfigurasi
DWELL_SECONDS   = 12      # ambang dwell time sesuai laporan
POLL_INTERVAL   = 1.0     # jeda pengecekan status (detik)
POLL_TIMEOUT    = 120     # menyerah setelah sekian detik
TABLE_PENDING   = "pending_images"
TABLE_LOGS      = "keamanan_logs"
TABLE_REJECTED  = "rejected_detections"

C = {"b": "\033[1m", "d": "\033[2m", "g": "\033[92m", "y": "\033[93m",
     "r": "\033[91m", "c": "\033[96m", "0": "\033[0m"}
if os.name == "nt":
    try:                                   # aktifkan warna di Windows 10+
        import ctypes
        ctypes.windll.kernel32.SetConsoleMode(
            ctypes.windll.kernel32.GetStdHandle(-11), 7)
    except Exception:
        C = {k: "" for k in C}

CONTOH_ENV = """SUPABASE_URL=https://xxxxxxxx.supabase.co
SUPABASE_KEY=eyJhbGciOi...
BUCKET=images
DEVICE_ID=ESP32CAM-01
"""

URL, KEY, BUCKET, DEVICE_ID = "", "", "", ""
SSL_CTX = None          # diisi kalau --insecure


# ----------------------------------------------------------------------------- konfigurasi berkas
def cmd_init():
    """Membuat berkas .env — menghindari Notepad yang diam-diam menambah akhiran .txt"""
    f = Path(__file__).with_name(".env")
    if f.exists():
        print(f"{C['y']}.env sudah ada di:{C['0']}\n   {f}")
        print(f"{C['d']}Tidak saya timpa. Buka berkas itu dan isi nilainya.{C['0']}")
        return 0
    f.write_text(CONTOH_ENV, encoding="utf-8")
    print(f"{C['g']}Berkas .env dibuat di:{C['0']}\n   {f}\n")
    print("Buka berkas itu, ganti nilainya dengan kredensial Supabase Anda, simpan, lalu jalankan:")
    print(f"   {C['b']}python simulator_esp32.py --check{C['0']}")
    return 0


def load_env():
    f = Path(__file__).with_name(".env")
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
    kurang = [k for k in ("SUPABASE_URL", "SUPABASE_KEY") if not os.environ.get(k)]
    if kurang:
        mirip = [p.name for p in f.parent.glob("*env*") if p.name != ".env"]
        pesan = [f"{C['r']}Konfigurasi kurang: {', '.join(kurang)}{C['0']}",
                 f"   Berkas .env dicari di : {C['b']}{f}{C['0']}",
                 f"   Ditemukan?            : "
                 f"{C['g']+'ya' if f.exists() else C['r']+'TIDAK ADA'}{C['0']}"]
        if mirip:
            pesan.append(f"   {C['y']}Ada berkas mirip: {mirip}{C['0']}")
            pesan.append(f"   {C['y']}Notepad sering menambah akhiran .txt. "
                         f"Namanya harus persis  .env{C['0']}")
        pesan.append(f"\n   Buat otomatis:  {C['b']}python simulator_esp32.py --init{C['0']}")
        sys.exit("\n".join(pesan))
    if os.environ["SUPABASE_URL"].startswith("https://xxxxxxxx"):
        sys.exit(f"{C['r']}Berkas .env masih berisi contoh bawaan.{C['0']}\n"
                 f"   Buka {f} dan isi dengan kredensial Supabase Anda yang sebenarnya.")
    return (os.environ["SUPABASE_URL"].rstrip("/"),
            os.environ["SUPABASE_KEY"],
            os.environ.get("BUCKET", "images"),
            os.environ.get("DEVICE_ID", "ESP32CAM-SIM"))


# ----------------------------------------------------------------------------- lapisan jaringan
class KoneksiGagal(Exception):
    """Supaya kegagalan jaringan tampil rapi, bukan traceback panjang."""


class Jawaban:
    """Peniru objek response requests, seperlunya saja."""
    __slots__ = ("status_code", "text")

    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text

    def json(self):
        try:
            return json.loads(self.text) if self.text else []
        except json.JSONDecodeError:
            return []


def H(extra=None):
    h = {"apikey": KEY, "Authorization": f"Bearer {KEY}"}
    if extra:
        h.update(extra)
    return h


def req(metode, url, headers=None, data=None, timeout=30):
    """Pengganti requests memakai urllib bawaan Python. Tanpa dependensi."""
    r = urllib.request.Request(url, data=data, method=metode)
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=timeout, context=SSL_CTX) as resp:
            return Jawaban(resp.status, resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        # 4xx/5xx tetap dianggap jawaban supaya pesan errornya bisa ditampilkan
        try:
            isi = e.read().decode("utf-8", "replace")
        except Exception:
            isi = ""
        return Jawaban(e.code, isi)
    except urllib.error.URLError as e:
        alasan = str(getattr(e, "reason", e))
        if "CERTIFICATE" in alasan.upper() or "SSL" in alasan.upper():
            raise KoneksiGagal(
                "sertifikat HTTPS ditolak — jaringan mungkin memakai proxy penyadap.\n"
                "        Coba tambahkan  --insecure  di akhir perintah.")
        if "getaddrinfo" in alasan or "Name or service" in alasan or "nodename" in alasan:
            raise KoneksiGagal("alamat tidak dikenal — periksa SUPABASE_URL dan koneksi internet")
        raise KoneksiGagal(f"tidak bisa menyambung — {alasan}")
    except socket.timeout:
        raise KoneksiGagal("server tidak menjawab tepat waktu (timeout)")
    except Exception as e:
        raise KoneksiGagal(f"kesalahan jaringan: {type(e).__name__}: {e}")


# ----------------------------------------------------------------------------- tampilan
def step(n, total, judul):
    print(f"\n{C['b']}[{n}/{total}] {judul}{C['0']}")


def ok(msg, t=None):
    waktu = f"  {C['d']}({t*1000:,.0f} ms){C['0']}" if t is not None else ""
    print(f"   {C['g']}OK{C['0']}  {msg}{waktu}")


def info(msg):
    print(f"   {C['d']}{msg}{C['0']}")


def fail(msg):
    print(f"   {C['r']}GAGAL{C['0']}  {msg}")


# ----------------------------------------------------------------------------- perintah
def cmd_check():
    print(f"{C['b']}Uji koneksi ke Supabase{C['0']}")
    print(f"   Python  : {sys.version.split()[0]}  (tanpa pustaka tambahan)")
    print(f"   URL     : {URL}")
    print(f"   Bucket  : {BUCKET}")
    print(f"   Device  : {DEVICE_ID}\n")
    sehat = True
    for tabel in (TABLE_PENDING, TABLE_LOGS, TABLE_REJECTED):
        try:
            t0 = time.perf_counter()
            r = req("GET", f"{URL}/rest/v1/{tabel}?select=*&limit=1", headers=H(), timeout=15)
            dt = time.perf_counter() - t0
            if r.status_code == 200:
                n = len(r.json())
                ok(f"tabel {tabel} terbaca ({n} baris contoh)", dt)
                if n == 0 and tabel == TABLE_PENDING:
                    print(f"      {C['y']}Perhatian: nol baris. Kalau tabel ini sebenarnya"
                          f" berisi, RLS memblokir kunci Anda{C['0']}")
                    print(f"      {C['y']}dan langkah 4 simulator akan gagal."
                          f" Jalankan --inspect untuk memastikan.{C['0']}")
            else:
                fail(f"tabel {tabel} -> HTTP {r.status_code}: {r.text[:110]}")
                sehat = False
        except KoneksiGagal as e:
            fail(f"tabel {tabel} -> {e}")
            sehat = False
    # Uji kemampuan yang benar-benar dipakai simulator: membaca isi bucket.
    # (endpoint /storage/v1/bucket/<nama> adalah operasi admin — anon key selalu 400,
    #  padahal unggah objek belum tentu bermasalah.)
    try:
        r = req("POST", f"{URL}/storage/v1/object/list/{BUCKET}",
                headers=H({"Content-Type": "application/json"}),
                data=json.dumps({"limit": 1, "prefix": ""}).encode(), timeout=15)
        if r.status_code == 200:
            ok(f"bucket {BUCKET} bisa dibaca ({len(r.json())} objek contoh)")
        elif r.status_code in (400, 401, 403):
            fail(f"bucket {BUCKET} -> HTTP {r.status_code} (izin ditolak)")
            print(f"      {C['y']}Kunci ini tidak berhak membaca Storage."
                  f" Umumnya karena memakai kunci anon.{C['0']}")
            print(f"      {C['y']}Pakai kunci service_role di .env.{C['0']}")
            sehat = False
        elif r.status_code == 404:
            fail(f"bucket '{BUCKET}' tidak ditemukan — periksa ejaan BUCKET di .env")
            sehat = False
        else:
            fail(f"bucket {BUCKET} -> HTTP {r.status_code}: {r.text[:110]}")
            sehat = False
    except KoneksiGagal as e:
        fail(f"bucket -> {e}")
        sehat = False
    if sehat:
        print(f"\n{C['g']}{C['b']}SIAP DIPAKAI{C['0']}")
    else:
        print(f"\n{C['r']}{C['b']}BELUM SIAP{C['0']}")
        print(f"{C['d']}Penyebab paling sering: SUPABASE_KEY memakai kunci anon."
              f" Ganti dengan service_role{C['0']}")
        print(f"{C['d']}(Supabase > Project Settings > API > service_role > Reveal),"
              f" lalu ulangi --check.{C['0']}")
    return 0 if sehat else 1


def cmd_inspect():
    terhalang = []
    for tabel in (TABLE_PENDING, TABLE_LOGS, TABLE_REJECTED):
        print(f"\n{C['b']}{tabel}{C['0']}")
        try:
            r = req("GET", f"{URL}/rest/v1/{tabel}?select=*&limit=1", headers=H(), timeout=15)
            rows = r.json()
            print(f"   {C['d']}HTTP {r.status_code}, {len(rows)} baris terbaca{C['0']}")
            if rows:
                for k, v in rows[0].items():
                    print(f"   {k:24s} {C['d']}{type(v).__name__:8s} contoh: {str(v)[:46]}{C['0']}")
            elif r.status_code == 200:
                terhalang.append(tabel)
                print(f"   {C['y']}Terbaca tanpa error, tapi nol baris.{C['0']}")
                print(f"   {C['y']}Kalau Anda yakin tabel ini BERISI, kemungkinan besar"
                      f" Row Level Security (RLS) memblokir{C['0']}")
                print(f"   {C['y']}kunci yang dipakai — bukan tabelnya yang kosong.{C['0']}")
            else:
                fail(f"HTTP {r.status_code}: {r.text[:120]}")
        except KoneksiGagal as e:
            fail(str(e))
    if terhalang:
        print(f"\n{C['b']}{C['y']}Diduga terhalang RLS: {', '.join(terhalang)}{C['0']}")
        if TABLE_PENDING in terhalang:
            print(f"{C['r']}PENTING: {TABLE_PENDING} wajib bisa dibaca, karena simulator"
                  f" menunggu perubahan status di tabel itu.{C['0']}")
        print(f"{C['d']}Solusi: pakai kunci service_role di .env, atau tambahkan"
              f" policy SELECT untuk kunci ini di Supabase.{C['0']}")
    return 0


def hitung_mundur(detik):
    print(f"\n{C['b']}[1/5] Sensor PIR aktif — menghitung dwell time{C['0']}")
    for s in range(1, detik + 1):
        bar = "#" * s + "." * (detik - s)
        tanda = f"{C['y']}menahan{C['0']}" if detik - s else f"{C['g']}AMBANG TERPENUHI{C['0']}"
        print(f"\r   [{bar}] {s:2d}/{detik} detik   {tanda}   ", end="", flush=True)
        time.sleep(1)
    print(f"\n   {C['d']}Di sistem asli, kalau subjek pergi sebelum detik ke-{detik},"
          f" penghitung di-reset dan tidak ada foto yang diambil.{C['0']}")


def cmd_run(gambar: Path, skip_dwell: bool):
    if not gambar.exists():
        sys.exit(f"{C['r']}File tidak ditemukan: {gambar}{C['0']}")
    data = gambar.read_bytes()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    nama_objek = f"sim_{stamp}_{gambar.name}"

    print("=" * 66)
    print(f"{C['b']}{C['c']}  SIMULATOR ESP32-CAM  ->  PIPELINE EDGE-CLOUD{C['0']}")
    print("=" * 66)
    print(f"   Foto    : {gambar.name}  ({len(data)/1024:.1f} KB)")
    print(f"   Device  : {DEVICE_ID}")
    print(f"   Objek   : {nama_objek}")

    T0 = time.perf_counter()

    if skip_dwell:
        print(f"\n{C['b']}[1/5] Dwell time dilewati{C['0']}")
        info(f"pada sistem asli ambangnya {DWELL_SECONDS} detik")
    else:
        hitung_mundur(DWELL_SECONDS)

    step(2, 5, "Mengunggah foto ke Supabase Storage")
    t0 = time.perf_counter()
    r = req("POST", f"{URL}/storage/v1/object/{BUCKET}/{nama_objek}",
            headers=H({"Content-Type": "image/jpeg"}), data=data, timeout=90)
    t_upload = time.perf_counter() - t0
    if r.status_code not in (200, 201):
        fail(f"HTTP {r.status_code}: {r.text[:160]}")
        return 1
    public_url = f"{URL}/storage/v1/object/public/{BUCKET}/{nama_objek}"
    ok("terunggah", t_upload)
    info("pembanding di laporan: rata-rata 13.146 ms (Tabel 8, halaman 38)")

    step(3, 5, f"Menyisipkan baris ke {TABLE_PENDING} (status = pending)")
    payload = json.dumps({"device_id": DEVICE_ID, "image_path": nama_objek,
                          "status": "pending"}).encode()
    t0 = time.perf_counter()
    r = req("POST", f"{URL}/rest/v1/{TABLE_PENDING}",
            headers=H({"Content-Type": "application/json",
                       "Prefer": "return=representation"}),
            data=payload, timeout=30)
    t_insert = time.perf_counter() - t0
    if r.status_code not in (200, 201):
        fail(f"HTTP {r.status_code}: {r.text[:200]}")
        info("Kalau errornya soal nama kolom, jalankan:  python simulator_esp32.py --inspect")
        return 1
    baris = r.json()
    row_id = baris[0].get("id") if baris else None
    ok(f"baris dibuat (id={row_id})", t_insert)
    info("mulai detik ini perangkat Edge sudah selesai — sisanya kerja Cloud")

    step(4, 5, "Menunggu processor.py di DigitalOcean (polling tiap 5 detik)")
    t0 = time.perf_counter()
    status, tunggu = None, 0.0
    while tunggu < POLL_TIMEOUT:
        try:
            q = req("GET", f"{URL}/rest/v1/{TABLE_PENDING}?id=eq.{row_id}&select=*",
                    headers=H(), timeout=15)
            b = q.json()
            status = b[0].get("status") if b else None
            if status and status != "pending":
                break
        except KoneksiGagal:
            pass
        tunggu = time.perf_counter() - t0
        print(f"\r   menunggu... {tunggu:5.1f} s   status={status}   ", end="", flush=True)
        time.sleep(POLL_INTERVAL)
    t_proses = time.perf_counter() - t0
    print()
    if not status or status == "pending":
        fail(f"belum diproses setelah {POLL_TIMEOUT} detik")
        info("Periksa apakah processor.py masih berjalan di server DigitalOcean.")
        return 1
    ok(f"status berubah menjadi '{status}'", t_proses)

    step(5, 5, "Memeriksa hasil akhir")
    hasil = None
    for label, tabel in (("ALARM DIKIRIM", TABLE_LOGS), ("ALARM DITAHAN", TABLE_REJECTED)):
        if hasil:
            break
        try:
            for b in req("GET", f"{URL}/rest/v1/{tabel}?select=*&order=id.desc&limit=5",
                         headers=H(), timeout=15).json():
                if nama_objek in json.dumps(b):
                    hasil = (label, tabel, b)
                    break
        except KoneksiGagal:
            pass

    total = time.perf_counter() - T0
    print("\n" + "=" * 66)
    if hasil:
        label, tabel, b = hasil
        warna = C["g"] if "DIKIRIM" in label else C["y"]
        print(f"{C['b']}{warna}  HASIL: {label}{C['0']}   (tercatat di {tabel})")
        for k in ("confidence", "person_count", "detected_objects", "object_count", "created_at"):
            if k in b and b[k] is not None:
                print(f"     {k:18s}: {b[k]}")
    else:
        print(f"{C['b']}{C['y']}  HASIL: status '{status}', baris belum terlihat di kedua tabel{C['0']}")
        info("mungkin nama kolom berbeda — cek dashboard Supabase langsung")
    print("=" * 66)
    print(f"{C['b']}  Rincian waktu{C['0']}")
    print(f"     Unggah ke Supabase   : {t_upload*1000:8,.0f} ms")
    print(f"     Insert antrean       : {t_insert*1000:8,.0f} ms")
    print(f"     Polling + inferensi  : {t_proses*1000:8,.0f} ms")
    print(f"     {C['b']}Total (tanpa dwell)  : {(t_upload+t_insert+t_proses)*1000:8,.0f} ms{C['0']}")
    if not skip_dwell:
        print(f"     Total termasuk dwell : {total*1000:8,.0f} ms")
    print(f"\n   {C['d']}Laporan menyebut latensi end-to-end 7–35 detik (halaman 38).{C['0']}")
    print(f"   {C['d']}Foto: {public_url}{C['0']}")
    return 0


def main():
    global URL, KEY, BUCKET, DEVICE_ID, SSL_CTX
    ap = argparse.ArgumentParser(description="Simulator ESP32-CAM untuk sidang online")
    ap.add_argument("gambar", nargs="?", help="berkas foto yang akan dikirim")
    ap.add_argument("--init", action="store_true", help="buat berkas .env kosong")
    ap.add_argument("--check", action="store_true", help="uji koneksi saja")
    ap.add_argument("--inspect", action="store_true", help="tampilkan kolom tabel")
    ap.add_argument("--skip-dwell", action="store_true", help="lewati hitung mundur 12 detik")
    ap.add_argument("--insecure", action="store_true",
                    help="lewati verifikasi sertifikat HTTPS (hanya kalau terpaksa)")
    a = ap.parse_args()

    if a.insecure:
        SSL_CTX = ssl.create_default_context()
        SSL_CTX.check_hostname = False
        SSL_CTX.verify_mode = ssl.CERT_NONE
        print(f"{C['y']}Peringatan: verifikasi sertifikat HTTPS dimatikan (--insecure).{C['0']}")

    if a.init:
        return cmd_init()
    if not (a.check or a.inspect or a.gambar):
        ap.print_help()
        return 1

    URL, KEY, BUCKET, DEVICE_ID = load_env()

    if a.check:
        return cmd_check()
    if a.inspect:
        return cmd_inspect()
    return cmd_run(Path(a.gambar), a.skip_dwell)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nDibatalkan.")
        sys.exit(130)
    except KoneksiGagal as e:
        print(f"\n   {C['r']}GAGAL{C['0']}  {e}")
        print(f"   {C['d']}Coba:  python simulator_esp32.py --check{C['0']}")
        sys.exit(1)
