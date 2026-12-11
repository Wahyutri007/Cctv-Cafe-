---
version: 1
slug: "web-pos-html"
primary_target: "web/pos.html"
related_targets: ["web/pos.css", "web/pos.js"]
---

# Kasir Cafe Monitor

Visitor mode: Operate. Kasir pada PC lokal, juga bisa dibuka pada browser ponsel.

THESIS: Pesanan menu dan pemilihan meja dari CCTV berada dalam satu alur kasir, dengan total yang selalu dihitung ulang di server.

OWN-WORLD: Mewarisi Manrope, rail hijau #24483d, bidang abu hijau dan putih, tombol hijau #356f60, serta komponen input, fokus, dan status Cafe Monitor.

STORY: Pengguna mengisi menu dan harga sendiri melalui Kelola Menu. Kasir mencari menu, mengatur jumlah, memilih makan di tempat atau bungkus, memilih meja siap dari dropdown CCTV, menyimpan pesanan, mencatat pembayaran, dan mencetak struk. Pesanan dan harga historis disimpan lokal. Status kamera yang belum pasti tidak menjadi meja siap.

FIRST VIEWPORT: Navigasi kasir, pesanan, dan kelola menu. Judul dengan akses kembali ke pemantauan. Katalog dan pencarian menempati kiri; keranjang, total, tipe layanan, dan dropdown meja berada di kanan. Pada ponsel katalog dan keranjang bertumpuk dengan tautan langsung ke keranjang. Keadaan awal kosong memiliki tindakan Tambah menu pertama.

FORM: Jalur code-led, komposisi katalog dan keranjang disematkan oleh permintaan pengguna. seed: none (pinned). User asks "buatkan aplikasi pos ... pas pilih tempat nanti ada dropdown data yg meja kosong sesuai cctv" and confirms "Saya isi sendiri lewat fitur Kelola Menu di POS".

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

Tidak ada menu atau transaksi demo pada produksi. Non tunai hanya mencatat pembayaran yang sudah diperiksa kasir; belum terhubung payment gateway. Gambar CCTV tetap berasal dari webcam nyata. Harga memakai rupiah bulat. Meja ditahan saat pesanan tersimpan sampai pelanggan terdeteksi duduk, pesanan dibatalkan, atau diselesaikan. Setelah duduk, status CCTV menentukan ketersediaan berikutnya.
