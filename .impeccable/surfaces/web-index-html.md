---
version: 1
slug: "web-index-html"
primary_target: "web/index.html"
related_targets: ["web/app.css","web/app.js","web/shell.css","web/shell.js","web/pos.html","web/pos.js","web/availability.css","web/display.js"]
---

# Dashboard Cafe Monitor

Visitor mode: Operate. Browser lokal pada PC Windows. Pengguna memilih meja, membaca status, dan melihat bukti kamera yang sesuai.

## Direction contract

THESIS: Meja memimpin alur kerja; kamera mengikuti pilihan meja. Tidak memulai layar dengan sederet metrik besar.

OWN-WORLD: Hijau gelap #24483D pada rail, putih #FFFFFF dan abu hijau #F4F6F4 sebagai bidang kerja, pilihan #356F60, amber dan merah hanya untuk status. Manrope dengan hierarki rapat. Tombol, tab, select, dan tabel web standar.

STORY: Pengguna membaca daftar meja per kamera, memilih satu meja untuk menyorot zona dan menampilkan kameranya, mengganti mode, lalu memeriksa riwayat sesi yang nyata. Sidebar yang sama memiliki kelompok CCTV (Pantauan, Cek meja kosong, Riwayat, Analitik, Pengaturan) dan POS (Kasir, Pesanan, Kelola menu). Pergantian submenu mempertahankan halaman dan draft kasir. Semua meja terlihat di dropdown dengan status; hanya yang terkonfirmasi siap dapat dipilih. Status dan alasan di pantauan, ketersediaan, serta kasir mengikuti sumber yang sama.

FIRST VIEWPORT: Rail navigasi berkelompok di kiri; judul dan ringkasan status di atas; daftar meja selebar sekitar 330 piksel di kiri ruang kerja; kamera terpilih besar di kanan dengan kontrol mode dan zona. Submenu POS mempertahankan rail dan memakai komposisi katalog serta keranjang yang ada. Pada ponsel, tombol Menu membuka navigasi kelompok yang sama. Signature interaction: berpindah CCTV dan POS tanpa membuka tab atau aplikasi lain, sementara draft kasir tetap tersimpan.

FORM: Pilihan pengguna adalah meja-utama, kandidat grounded pertama (pick), menggantikan assignment kandidat keempat; seed:bd18e5dbafbfcc71. Rancangan disetujui: .impeccable/mocks/decision/meja-utama.html. Jalur code-led. Tidak ada comp raster yang dihasilkan.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

## Constraints

Pertahankan mesin YOLO dan format zona/CSV. Keadaan kosong, terisi, memeriksa, belum yakin, dijeda, serta kamera terputus harus berbeda. Gambar kamera tidak disimpan otomatis. Antarmuka dan uji memakai webcam dan data asli, tanpa hasil demo.
