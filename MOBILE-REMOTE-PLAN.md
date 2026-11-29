# Rencana Relay 0.5.0

Percepat respons touchpad dan kursor, tambahkan fullscreen Android, dan rapikan kontrol di sekitar tampilan layar.

## Mengapa terasa lambat

| Yang terasa di ponsel | Temuan di Relay 0.4.0 |
| --- | --- |
| Gerakan atau klik kadang terlambat sampai di laptop | Android memproses input dan permintaan gambar lewat satu antrean. Input mendapat prioritas sebelum permintaan berikutnya, tetapi tetap menunggu permintaan gambar yang sudah berjalan. Wi-Fi juga menutup koneksi HTTPS setelah setiap permintaan. |
| Kursor di laptop sudah bergerak, tetapi di ponsel terlihat meloncat | Browser mengunggah satu JPEG lalu menunggu 400 ms sebelum mengulang, sehingga gambar baru muncul paling cepat sekitar 2,5 fps. Android juga menunggu 360 ms setelah menerima frame sebelum meminta lagi. Waktu jaringan dan dekode gambar menambah jeda. |

Temuan ini berasal dari kode. Ukur kedua jenis lag di perangkat fisik sebelum menentukan kontribusi masing-masing pada koneksi pengguna.

## 1. Pisahkan jalur input dari pembaruan layar

- Catat baseline 0.4.0 untuk waktu dari sentuhan ke gerak kursor di laptop, waktu dari sentuhan ke perubahan yang terlihat di ponsel, dan fps gambar unik. Gunakan pencatatan waktu di antrean Android dan backend Linux untuk menemukan hambatan, lalu gunakan perekaman kedua layar untuk mengukur latensi ujung ke ujung.
- Setelah pairing, negosiasikan koneksi TLS persisten dua arah dengan pesan input, status, dan frame yang dapat dibedakan. Jalankan pengiriman input dan penerimaan frame secara independen. Pakai protokol baru yang sama di Wi-Fi dan di dalam terowongan internet yang ada. Gunakan jalur 0.4.0 jika salah satu perangkat belum mendukungnya.
- Gabungkan gerakan pointer dalam interval pendek, mulai dari 16–33 ms, dengan akumulasi delta yang terbatas. Kirim klik, tombol keyboard, serta awal dan akhir drag segera dengan urutan relatif terhadap gerakan yang masih menunggu. Sediakan ruang untuk pelepasan tombol saat koneksi melambat.
- Pertahankan persetujuan kontrol dari laptop dan otorisasi per sesi. Segera cabut akses dan lepaskan drag saat sharing berhenti, izin dicabut, ponsel terputus, atau batas waktu drag tercapai.

## 2. Buat tampilan kursor lebih halus

- Gunakan frame baru dari browser untuk mengatur jadwal pengambilan gambar. Mulai uji pada 12–15 fps. Turunkan kualitas atau fps jika jaringan melambat, dan simpan paling banyak satu frame terbaru yang menunggu dikirim atau didekode supaya tampilan cepat menyusul setelah koneksi pulih.
- Jalankan dekode gambar di luar thread UI. Teruskan hanya frame terbaru yang selesai ke tampilan Android.
- Verifikasi kursor ikut tertangkap pada layar dan jendela yang dibagikan di X11 dan Wayland. Ukur hasil dengan kursor laptop dan kursor yang terlihat di ponsel.

## 3. Fullscreen dan layout kontrol Android

| Tampilan | Perilaku |
| --- | --- |
| Tampilan biasa | Layar laptop menjadi elemen utama. Toolbar ringkas menampilkan nama laptop, status, dan tombol **Fullscreen**. Tombol **Touchpad** dan **Keyboard** tetap mudah dijangkau di bawah gambar. |
| Fullscreen | Gambar memakai area layar ponsel dan bilah sistem disembunyikan. Gambar mempertahankan rasio aspek. Ketuk gambar untuk memunculkan toolbar dan akses kontrol. Tombol **Kembali** menutup panel yang terbuka terlebih dahulu, lalu keluar dari fullscreen. |
| Panel Touchpad | Area sentuh yang besar dengan klik, klik kanan, drag, dan scroll dikelompokkan di dekatnya. Di potret panel terbuka dari bawah. Di lanskap panel terbuka di samping agar gambar tetap terlihat. |
| Panel Keyboard | Kolom teks dan **Send** mudah dijangkau saat keyboard Android terbuka. Enter, Backspace, Esc, dan panah tetap tersedia. Peringatan clipboard ditampilkan di dekat kolom teks saat mode clipboard aktif. |

Pertahankan sesi dan draf teks saat memutar perangkat atau masuk dan keluar dari fullscreen. Letakkan **Disconnect** di toolbar dan sediakan label aksesibilitas serta area sentuh minimal 48 dp untuk tombol.

## Kriteria penerimaan

- Pada Wi-Fi yang stabil, target awal p95 adalah **≤100 ms** dari sentuhan ke gerakan di laptop dan **≤200 ms** dari sentuhan ke gerakan yang terlihat di ponsel. Target tampilan adalah **12–15 fps** saat layar berubah terus. Catat profil pengujian dan angka sebelum serta sesudah.
- Uji melalui relai internet dengan profil RTT dan bandwidth yang sama untuk kedua versi. Targetkan penurunan minimal **40%** pada p95 jeda yang terlihat di ponsel. Pada koneksi yang sengaja diperlambat, pastikan tampilan kembali ke frame terbaru saat koneksi pulih dan drag dilepas saat koneksi putus.
- Uji di ponsel Android fisik dalam potret dan lanskap, dengan keyboard terbuka, tombol Kembali, dan rotasi saat terhubung. Periksa fullscreen, keterbacaan, jangkauan kontrol, serta kemampuan kembali ke tampilan biasa.
- Uji klik, drag, scroll, teks, tombol khusus, izin yang ditolak atau dicabut, dan kompatibilitas dengan 0.4.0 di Wi-Fi serta internet. Cakup Linux X11, GNOME Wayland, dan KDE Wayland.

## Bagian kode yang terkait

- Antrean input, tampilan Android, dan dekode frame. [MainActivity.java](android/src/com/relaydesktop/remote/MainActivity.java#L265)
- Koneksi HTTPS lokal dan terowongan internet. [PairClient.java](android/src/com/relaydesktop/remote/PairClient.java#L151) · [InternetTunnel.java](android/src/com/relaydesktop/remote/InternetTunnel.java#L48)
- Pengambilan frame dan validasi izin kontrol. [web/app.js](web/app.js#L247) · [companion/server.py](companion/server.py#L338)
