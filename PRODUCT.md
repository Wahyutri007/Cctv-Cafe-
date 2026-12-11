# Cafe Monitor

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Pengguna yang mengoperasikan pemantauan meja kafe pada PC Windows dengan dua webcam.
Pemilik dan staf operasional merupakan perkiraan peran dari konteks; peran akun belum ditentukan.

## Product Purpose

Menampilkan kamera asli, status meja, durasi sesi, dan riwayat dalam satu dashboard browser.
Pengguna harus mudah memilih mode Presence, Pose ketat, atau Hybrid untuk setiap kamera.

## Operating Context

Berjalan lokal pada PC pengguna. Dua webcam mengawasi area berbeda.
Kamera pertama bekerja baik dengan DirectShow dan kamera kedua dengan MSMF, pada 1280x720.
Zona tersimpan terpisah di data/cam0 dan data/cam1. CSV sesi berada di output masing-masing kamera.

## Capabilities and Constraints

- Pertahankan YOLO Ultralytics, ByteTrack, Clock, Table, serta konfigurasi dan path yang dapat diubah.
- Gunakan webcam nyata. Jangan menyajikan data demo sebagai hasil pemantauan.
- Foto dan rekaman hanya atas tindakan manual; gambar kamera tidak disimpan otomatis.
- Kata-kata kontrol dan pesan kepada pengguna berbahasa Indonesia.
- Pose belum divalidasi terhadap catatan manual; status belum yakin harus terlihat jelas.
- Orang meninggalkan meja sementara belum dibedakan otomatis dari mengakhiri penggunaan meja.
- Integrasi ke web yang sudah ada dan database belum diputuskan; dashboard lokal tidak mengasumsikan stack web tersebut.
- Alert pelayan dan integrasi pesan di luar cakupan perubahan antarmuka ini.
- POS lokal pada /pos memiliki menu yang diisi pengguna, keranjang, pesanan dan pembayaran rupiah, struk, serta riwayat tersimpan di SQLite. Dropdown makan di tempat hanya menawarkan meja siap dari CCTV dan belum ditahan pesanan lain.
- Pembayaran non tunai dicatat setelah diperiksa kasir; belum ada payment gateway. POS tidak membuat menu atau transaksi contoh pada produksi.

## Stack

Python yang sudah ada menjadi mesin monitoring. Dashboard lokal memakai FastAPI dan frontend HTML/CSS/JavaScript.
Ini pilihan implementasi untuk antarmuka browser yang dikonfirmasi pengguna, bukan perubahan stack web lain milik pengguna.

## Evidence on Hand

Kode dan tes pada proyek, zona meja yang digambar pengguna, CSV sesi nyata, serta laporan pengujian runtime dua webcam.
Tidak ada nama merek kafe, logo, referensi visual, atau data akurasi berlabel yang diberikan.

## Product Principles

- Tampilkan ketidakpastian, jeda, dan kamera terputus sebagai keadaan yang berbeda dari meja kosong.
- Utamakan gambar kamera dan keterbacaan status meja.
- Setiap kontrol harus mengubah kondisi aplikasi yang sebenarnya.
- Pertahankan jalur CLI dan data yang sudah dipakai.
