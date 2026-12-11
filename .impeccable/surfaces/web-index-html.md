---
version: 1
slug: "web-index-html"
primary_target: "web/index.html"
related_targets: ["web/app.css","web/app.js"]
---

# Dashboard Cafe Monitor

Visitor mode: Operate. Browser lokal pada PC Windows. Pengguna memilih meja, membaca status, dan melihat bukti kamera yang sesuai.

## Direction contract

THESIS: Meja memimpin alur kerja; kamera mengikuti pilihan meja. Tidak memulai layar dengan sederet metrik besar.

OWN-WORLD: Hijau gelap #24483D pada rail, putih #FFFFFF dan abu hijau #F4F6F4 sebagai bidang kerja, pilihan #356F60, amber dan merah hanya untuk status. Manrope dengan hierarki rapat. Tombol, tab, select, dan tabel web standar.

STORY: Pengguna membaca daftar meja per kamera, memilih satu meja untuk menyorot zona dan menampilkan kameranya, mengganti mode, lalu memeriksa riwayat sesi yang nyata.

FIRST VIEWPORT: Rail navigasi di kiri; judul dan ringkasan status di atas; daftar meja selebar sekitar 330 piksel di kiri ruang kerja; kamera terpilih besar di kanan dengan kontrol mode dan zona. Kamera lain dapat dipilih atau ditampilkan bersama. Signature interaction: memilih meja memindahkan fokus kamera dan menyorot poligonnya tanpa menghentikan kamera lain.

FORM: Pilihan pengguna adalah meja-utama, kandidat grounded pertama (pick), menggantikan assignment kandidat keempat; seed:bd18e5dbafbfcc71. Rancangan disetujui: .impeccable/mocks/decision/meja-utama.html. Jalur code-led. Tidak ada comp raster yang dihasilkan.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

## Constraints

Pertahankan mesin YOLO dan format zona/CSV. Keadaan kosong, terisi, memeriksa, belum yakin, dijeda, serta kamera terputus harus berbeda. Gambar kamera tidak disimpan otomatis. Antarmuka dan uji memakai webcam dan data asli, tanpa hasil demo.
