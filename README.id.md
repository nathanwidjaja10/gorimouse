# GoriMouse

Kotak perkakas kecil di bar menu macOS untuk Anda yang menjalankan banyak layanan lokal (dan banyak chat Claude Code):

- **Panel kendali**: satu kartu per layanan lokal dengan tombol nyalakan, speedometer pemakaian resource (merah bila lebih dari 20 % laptop), dan tombol hentikan.
- **Office Board**: kantor pixel tempat setiap chat Claude Code menjadi karakter kecil yang bekerja, berpikir, menunggu Anda, atau tidur. Tampil sebagai widget di desktop.
- **Meeting Assistant**: merekam rapat dari tab browser (atau file unggahan), mentranskripnya dengan Gemini, lalu membuat ringkasan, keputusan, dan action item.
- **AutoScreenshot**: mengambil tangkapan layar tiap N detik ke folder pilihan Anda.
- **Website Anda sendiri**: tambahkan server dev atau situs lokal apa pun ke panel supaya bisa dinyalakan, dipantau, dan dihentikan dari bar menu.

<p align="center"><img src="docs/screenshots/office-board.png" alt="Office Board" width="640"></p>
<p align="center"><img src="docs/screenshots/control-panel.png" alt="Panel kendali" width="360"></p>

Hanya macOS (Swift/AppKit). Dikembangkan dan diuji di Apple Silicon dengan macOS 26; Mac Intel dan versi macOS lama belum diuji.

## Pasang lewat AI agent (disarankan)

Buka repositori ini di Claude Code, Codex, Cursor, atau agen coding lain, lalu katakan:

> **install this repo on my computer**

Agen membaca [`AGENTS.md`](AGENTS.md), memeriksa komputer Anda, menanyakan bagian mana yang diinginkan, meminta persetujuan sebelum menyentuh `~/.claude/settings.json`, memasang, lalu memverifikasi dengan `./doctor.sh`.

Belum punya repo-nya? Katakan: *"clone https://github.com/nathanwidjaja10/gorimouse and install it on my computer"*.

## Pasang manual

Prasyarat: macOS, Xcode Command Line Tools (`xcode-select --install`), Python 3.9+ (3.12+ untuk Meeting Assistant). Untuk hook Claude Code tambahkan `git` dan [`uv`](https://docs.astral.sh/uv/) (`brew install uv`). Untuk Meeting Assistant tambahkan `ffmpeg` (`brew install ffmpeg`).

```bash
git clone https://github.com/nathanwidjaja10/gorimouse.git
cd gorimouse
./install.sh --with-hooks     # hilangkan --with-hooks bila tidak mau hook Claude Code
./doctor.sh
```

Isi lengkap yang dikerjakan `install.sh` ada di [`AGENTS.md`](AGENTS.md#side-effects-of-the-installer-so-you-can-report-them). Opsi: `--no-meeting`, `--no-screenshot`, `--login-item`, `--no-open`, `--help`.

Setelah itu:
1. Restart sesi Claude Code yang masih terbuka (supaya memuat hook).
2. Klik ikon speedometer di bar menu, tekan **Start** pada *Office Board*, lalu buka <http://127.0.0.1:8060/> (atau lihat widget di desktop).
3. Meeting Assistant: ambil key Gemini gratis di <https://aistudio.google.com/apikey>, isikan ke `services/meeting-assistant/.env` sebagai `GEMINI_API_KEY=`. Tanpa key, UI tetap bisa dicoba dengan `DRY_RUN=1`.

## Cara pakai

| Yang ingin dilakukan | Caranya |
|---|---|
| Buka panel kendali | Klik ikon speedometer di bar menu |
| Nyalakan / hentikan layanan | Tombol Start dan Stop di kartunya. Stop mengirim SIGTERM ke seluruh pohon proses, lalu SIGKILL setelah 3 detik |
| Kartu merah | Layanan memakai lebih dari 20 % laptop (yang terbesar antara CPU dan RAM). Ubah `threshold_percent` di config |
| Opsi jendela (zoom, selalu di atas) | Klik kanan ikon bar menu |

Widget tidak pernah menyalakan layanan sendiri. Layanan yang dinyalakan dari Terminal tetap terbaca lewat port-nya dan bisa dihentikan dari panel.

### Menambah website Anda sendiri
Perintah apa pun + port menjadi satu kartu:

```bash
python3 scripts/add-service.py --id myapp --name "My app" \
  --command 'cd ~/projects/myapp && exec npm run dev' --port 5173
```

Atau katakan ke agen Anda: *"add my project at ~/projects/myapp to GoriMouse"*. Panduan lengkap dengan contoh: [`docs/add-your-site.md`](docs/add-your-site.md).

### Office Board singkatnya
- Satu karakter per chat Claude Code, satu jenis karakter per proyek (manusia, kucing, robot, kelinci, beruang, katak), diatur di `office/roles.json`.
- Status: bekerja (nama tool di bubble), berpikir, **menunggu** (`!` merah untuk izin, `?` kuning untuk pertanyaan yang harus Anda jawab), selesai, diam. Chat yang senyap 2 jam hilang dari papan.
- Klik karakter untuk pop-up berisi prompt cepat yang bisa disalin lalu ditempel ke chat. Chat yang disematkan di aplikasi desktop Claude tampil sebagai chip.
- Hanya membaca: mendengarkan di 127.0.0.1 saja, tidak memanggil jaringan, dan hanya membaca (tidak pernah menulis) file sesi aplikasi desktop Claude untuk judul dan pin.
- `python3 office/server.py --demo` menjalankannya dengan chat palsu (dipakai untuk screenshot, berguna untuk mencoba tanpa hook).
Selengkapnya di [`office/README.md`](office/README.md).

## Struktur

```
widget/     aplikasi bar menu (Swift): main.swift, Core.swift, Panel.swift, ikon, build.sh
office/     server Office Board (stdlib Python) + halaman (canvas) + roles.json
services/
  meeting-assistant/   aplikasi FastAPI, transkripsi Gemini, UI web, tes
  auto-screenshot/     aplikasi SwiftUI kecil
scripts/    add-service.py
docs/       add-your-site.md, troubleshooting.md, screenshot
install.sh  doctor.sh  uninstall.sh  AGENTS.md  NOTICE.md
```

## Hapus

```bash
./uninstall.sh            # aplikasi, login item, config layanan
./uninstall.sh --hooks    # sekaligus hook Claude Code (settings.json dicadangkan dulu)
./uninstall.sh --purge    # sekaligus data/.env Meeting Assistant dan database Office Board
```

## Batasan (daftar jujur)
- Panggilan Gemini sungguhan dan perekaman tab Meet/Zoom sungguhan belum diuji ujung ke ujung di semua konfigurasi; tes otomatis berjalan offline. Rekam tab hanya di Chrome/Edge desktop.
- Office Board membaca file internal aplikasi desktop Claude (preset sesi, judul, pin). Bila format itu berubah di versi mendatang, chat tetap muncul tetapi judul dan pin bisa hilang.
- Klien hook Claude Code dipasang dari upstream pada commit yang dikunci; bila installer upstream berubah, `install.sh` mungkin perlu diperbarui.
- Windows dan Linux tidak didukung.

## Atribusi dan lisensi
Klien hook Claude Code dan ide awal kantor pixel untuk Claude Code berasal dari
[**Claude Office Visualizer** karya Paul Robello](https://github.com/paulrobello/claude-office) (MIT). Repo ini tidak membundel kodenya; ia dipasang dari upstream. Lihat [`NOTICE.md`](NOTICE.md).

GoriMouse dirilis dengan lisensi MIT, © 2026 Jonathan Albertus Widjaja. Versi Inggris: [`README.md`](README.md).
