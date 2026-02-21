from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import StreamingResponse
import face_recognition
import numpy as np
import psycopg2
import json
from datetime import datetime
import pandas as pd
import io

app = FastAPI()

# ⚠️ GANTI DENGAN LINK SUPABASE MILIKMU!
DB_DSN = "postgresql://postgres.oivdtavqmtilluhvfxaa:Boma-admin123!@aws-1-ap-southeast-1.pooler.supabase.com:6543/postgres"

def get_db_connection():
    try:
        conn = psycopg2.connect(DB_DSN)
        return conn
    except Exception as e:
        print(f"Error koneksi database: {e}")
        return None

@app.post("/daftar")
async def daftar_wajah(nama: str = Form(...), role: str = Form(...), file: UploadFile = File(...)):
    """Endpoint untuk mendaftarkan wajah karyawan baru ke Database"""
    contents = await file.read()
    nparr = np.frombuffer(contents, np.uint8)
    
    import cv2
    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    rgb_img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    encodings = face_recognition.face_encodings(rgb_img)
    if len(encodings) == 0:
        return {"status": "error", "message": "Wajah tidak terdeteksi di foto!"}
    
    # Ubah array numpy ke list agar bisa disimpan sebagai teks (JSON) di database
    encoding_list = encodings[0].tolist()
    encoding_json = json.dumps(encoding_list)

    conn = get_db_connection()
    if conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO users (nama, role, face_encoding) VALUES (%s, %s, %s)",
            (nama, role, encoding_json)
        )
        conn.commit()
        cursor.close()
        conn.close()
        return {"status": "success", "message": f"Wajah {nama} berhasil didaftarkan!"}
    return {"status": "error", "message": "Database error"}

@app.post("/absen")
# 👇 PASTIKAN PARAMETER jenis_scan DITAMBAHKAN DI SINI
async def absen_wajah(file: UploadFile = File(...), jenis_scan: str = Form("PRESENSI")):
    # ... (kodingan baca foto dan deteksi wajah tetap SAMA) ...
    # ... (Langsung menuju bagian setelah wajah ditemukan (recognized_user_id)) ...

    today = datetime.now().date()
    now_time = datetime.now()
    waktu_str = now_time.strftime("%H:%M WIB")

    conn = get_db_connection()
    cursor = conn.cursor()
    # 👇 Tarik data Jeda juga dari Database
    cursor.execute("SELECT id, jam_masuk, status, waktu_mulai_jeda, total_jeda_detik FROM attendance WHERE user_id = %s AND tanggal = %s", (recognized_user_id, today))
    record = cursor.fetchone()

    tipe_absen = ""
    message = ""

    if jenis_scan == "PRESENSI":
        if record:
            record_id, jam_masuk, status, waktu_mulai_jeda, total_jeda_detik = record
            
            # Cegah kecurangan: Ga bisa pulang kalau statusnya masih "JEDA"
            if status == "JEDA":
                return {"status": "error", "message": "Anda sedang dalam status Izin/Jeda. Harap tekan tombol 'Izin / Jeda' untuk menyelesaikan masa izin Anda terlebih dahulu.", "tipe": "ERROR"}
            
            # Cegah kecurangan: Ga bisa absen lagi kalau sudah "SELESAI"
            if status == "SELESAI":
                return {"status": "error", "message": "Anda sudah berhasil melakukan absen keluar hari ini.", "tipe": "ERROR"}

            # --- LOGIKA ABSEN KELUAR (LOGOUT) DENGAN PEMOTONGAN JEDA ---
            durasi_kotor_detik = (now_time - jam_masuk).total_seconds()
            total_jeda = float(total_jeda_detik) if total_jeda_detik else 0.0
            
            # Durasi kerja murni
            durasi_bersih_detik = durasi_kotor_detik - total_jeda
            durasi_bersih_jam = durasi_bersih_detik / 3600.0
            
            role_aman = recognized_role.strip().lower() if recognized_role else ""
            target_jam = 9 if role_aman == "magang kuliah" else 12
            target_detik = target_jam * 3600
            
            # Anti Spam Login (5 Menit)
            if durasi_bersih_detik < 300:
                return {"status": "cooldown", "message": "Anda baru saja melakukan presensi masuk. Sesi login Anda sudah aktif."}

            # Cek Skenario Pulang Cepat (Berdasarkan waktu BERSIH, bukan waktu kotor)
            elif durasi_bersih_detik < target_detik:
                sisa_detik = target_detik - durasi_bersih_detik
                sisa_jam = int(sisa_detik // 3600)
                sisa_menit = int((sisa_detik % 3600) // 60)
                teks_sisa = f"{sisa_jam} jam {sisa_menit} menit" if sisa_jam > 0 else f"{sisa_menit} menit"
                if sisa_menit == 0: teks_sisa = "kurang dari 1 menit"
                
                pesan_pengingat = f"Halo {recognized_nama},\n{recognized_role} tidak dapat logout sebelum mencapai target {target_jam} jam kerja murni.\n(Sisa waktu kerja : {teks_sisa})"
                return {"status": "warning", "message": pesan_pengingat}
                
            # Lolos target jam bersih! Pulang.
            lembur_detik = round(durasi_bersih_detik - target_detik, 2)
            cursor.execute(
                "UPDATE attendance SET jam_keluar = %s, durasi_jam = %s, lembur_score = %s, status = 'SELESAI' WHERE id = %s",
                (now_time, round(durasi_bersih_jam, 2), lembur_detik, record_id)
            )
            message = f"Absen Keluar berhasil, {recognized_nama}!"
            tipe_absen = "LOGOUT"
        else:
            # --- LOGIKA ABSEN MASUK (LOGIN) ---
            cursor.execute(
                "INSERT INTO attendance (user_id, tanggal, jam_masuk, status, total_jeda_detik) VALUES (%s, %s, %s, 'BEKERJA', 0)",
                (recognized_user_id, today, now_time)
            )
            message = f"Absen Masuk berhasil, {recognized_nama}!"
            tipe_absen = "LOGIN"

    elif jenis_scan == "JEDA":
        if not record:
            return {"status": "error", "message": "Anda belum melakukan Absen Masuk. Tidak bisa mengaktifkan Izin/Jeda.", "tipe": "ERROR"}
        
        record_id, jam_masuk, status, waktu_mulai_jeda, total_jeda_detik = record

        if status == "SELESAI":
             return {"status": "error", "message": "Sesi kerja Anda sudah selesai. Tidak bisa Izin/Jeda.", "tipe": "ERROR"}

        if status == "BEKERJA":
            # --- MULAI JEDA ---
            cursor.execute("UPDATE attendance SET status = 'JEDA', waktu_mulai_jeda = %s WHERE id = %s", (now_time, record_id))
            message = f"Masa Izin/Jeda Waktu dimulai, {recognized_nama}. Silakan beristirahat."
            tipe_absen = "MULAI_JEDA"
        elif status == "JEDA":
            # --- SELESAI JEDA ---
            jeda_saat_ini = (now_time - waktu_mulai_jeda).total_seconds()
            akumulasi_jeda = float(total_jeda_detik if total_jeda_detik else 0.0) + jeda_saat_ini
            
            cursor.execute("UPDATE attendance SET status = 'BEKERJA', waktu_mulai_jeda = NULL, total_jeda_detik = %s WHERE id = %s", (akumulasi_jeda, record_id))
            
            jeda_menit = int(jeda_saat_ini // 60)
            message = f"Selamat bekerja kembali, {recognized_nama}! (Durasi Izin: {jeda_menit} menit terpotong dari jam kerja)."
            tipe_absen = "SELESAI_JEDA"

    conn.commit()
    cursor.close()
    conn.close()

    return {
        "status": "success", 
        "message": message,
        "tipe": tipe_absen,
        "waktu": waktu_str 
    }

@app.get("/export")
async def export_excel():
    """Endpoint untuk mendownload laporan absen ke Excel"""
    conn = get_db_connection()
    
    # Query dengan format jam pesanan HRD
    query = """
    SELECT 
        a.tanggal, 
        u.nama, 
        u.role, 
        to_char(a.jam_masuk, 'HH24:MI:SS') as jam_masuk, 
        to_char(a.jam_keluar, 'HH24:MI:SS') as jam_keluar, 
        a.durasi_jam, 
        a.lembur_score, 
        a.status 
    FROM attendance a 
    JOIN users u ON a.user_id = u.id 
    ORDER BY a.tanggal DESC, a.jam_masuk DESC
    """
    df = pd.read_sql_query(query, conn)
    conn.close()

    # Buat file excel di memory
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Laporan Absensi')
    
    output.seek(0)
    
    # 👈 TAMBAHKAN TANGGAL HARI INI KE NAMA FILE
    tanggal_hari_ini = datetime.now().strftime("%Y-%m-%d") # Menghasilkan format YYYY-MM-DD
    nama_file = f"laporan_absensi_{tanggal_hari_ini}.xlsx"

    # Kirim sebagai file download dengan nama dinamis
    headers = {
        'Content-Disposition': f'attachment; filename="{nama_file}"'
    }
    return StreamingResponse(output, headers=headers, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')