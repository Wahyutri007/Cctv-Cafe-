---
version: 1
slug: "web-display-html"
primary_target: "web/display.html"
related_targets: ["web/display.css", "web/display.js"]
---

# Layar informasi pengunjung

Visitor mode: Operate. Layar pintu masuk dan browser ponsel.

THESIS: Pengunjung langsung menemukan meja yang telah terkonfirmasi siap, dengan lokasi yang berasal dari konfigurasi nyata.

OWN-WORLD: Mewarisi Manrope, bidang putih dan abu hijau, aksen hijau #356f60, serta warna status dan label teks Cafe Monitor.

STORY: Pemantauan menampilkan gambar CCTV langsung dengan zona dan lima status per meja di atasnya. Pengunjung membaca lokasi dan memilih meja siap. Durasi sesi terlihat pada zona dan daftar meja, berhenti sementara selama ditinggal, lalu berlanjut saat kembali sebelum batas jeda. Perubahan dari dipakai atau kotor menjadi siap menyorot zona pada kamera selama 20 detik. Saat data terputus, gambar ditutup pemberitahuan dan ketersediaan menjadi belum pasti.

FIRST VIEWPORT: Judul, waktu, tombol layar penuh, jumlah meja siap, dan grid CCTV asli per lantai atau area. Zona berwarna dengan nama serta status di atas gambar. Daftar status ringkas mengikuti kamera masing-masing.

FORM: Perluasan dashboard yang ada. Jalur code-led. seed: none (pinned). User selected "ketersedian meja itu langsung di tampilkan dlam bentuk cctv nya", five readiness statuses, and temporary highlighting of a newly ready table.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

Lantai belum diberikan pengguna. Gunakan nama area kamera sampai konfigurasi tersedia. Pemeriksaan kebersihan memerlukan zona permukaan dan Bionic lokal, dengan hasil tidak pasti jika belum siap. Tidak ada data demo pada endpoint produksi.
