<div align="center">

# 📦 catbox-cli

**Upload files to [catbox.moe](https://catbox.moe) from your terminal and get a link back.**

![Python](https://img.shields.io/badge/Python-3.9%2B-7aa2f7?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Linux-bb9af7?logo=linux&logoColor=white)
![Dependencies](https://img.shields.io/badge/pip%20dependencies-none-9ece6a)

</div>

---

## ✨ Features

- 🚀 **Fast uploads** with a live progress bar, speed and ETA
- 🎨 **Tokyo Night** interface
- 🖱️ **Interactive mode** with drag and drop
- 📸 **Screenshot upload**: select a region, get a link
- 📎 **Clipboard upload**: copy an image or file, then run `catbox -c`
- ⏳ **Temporary links** via [Litterbox](https://litterbox.catbox.moe), up to 1 GB
- 🧹 **Metadata stripping** for photos and videos
- 🕘 **Searchable upload history**
- 🔁 **Automatic retries** with backoff
- 📋 **Clipboard copy** of finished links
- 🧩 **Script friendly**: links go to stdout, everything else to stderr

## 📥 Installation

```bash
git clone https://github.com/<your-username>/catbox-cli.git
cd catbox-cli
install -Dm755 catbox.py ~/.local/bin/catbox
```

Make sure `~/.local/bin` is on your `PATH`.

### 🔌 Optional tools

| Feature | Needs | Fedora |
|---|---|---|
| 📋 Clipboard (`-c` and link copying) | `wl-clipboard` or `xclip` | `sudo dnf install wl-clipboard xclip` |
| 🧹 `--strip` | `exiftool` | `sudo dnf install perl-Image-ExifTool` |
| 📸 `--shot` | one screenshot tool | see below |

📸 Supported screenshot tools: `spectacle` (KDE), `grim` + `slurp` (Sway, Hyprland), `maim` (X11), `flameshot`, `gnome-screenshot`.

## 🚀 Usage

```bash
catbox video.mp4                  # 📤 upload one file
catbox a.png b.gif "my clip.mkv"  # 📚 upload several
catbox                            # 🖱️ interactive mode
catbox --shot                     # 📸 screenshot and upload
catbox --clip                     # 📎 upload what you just copied
catbox --temp 24h big.mp4         # ⏳ temporary link
catbox --strip photo.jpg          # 🧹 remove metadata first
catbox --history                  # 🕘 last 20 uploads
catbox --history clip             # 🔍 search history
url=$(catbox -n image.png)        # 🧩 capture the link
```

In interactive mode, type `:shot` to take a screenshot, `:clip` to upload the clipboard, `:history` to list uploads, or `q` to quit.

## ⚙️ Options

| Option | Description |
|---|---|
| `-s`, `--shot` | Screenshot a region and upload it |
| `-c`, `--clip` | Upload the image or files on the clipboard |
| `-t`, `--temp TIME` | Temporary link: `1h`, `12h`, `24h` or `72h` |
| `-x`, `--strip` | Remove metadata before uploading |
| `-H`, `--history [SEARCH]` | List past uploads |
| `-r`, `--retries N` | Retries on network or server errors (default `3`) |
| `-u`, `--userhash HASH` | Upload to your Catbox account |
| `-n`, `--no-copy` | Don't copy links to the clipboard |
| `-V`, `--version` | Show the version |
| `-h`, `--help` | Show help |

## 📏 Limits

| | Catbox | Litterbox (`--temp`) |
|---|---|---|
| Max file size | 200 MB | 1 GB |
| Max GIF size | under 20 MB | 1 GB |
| Lifetime | long term | 1 to 72 hours |

🚫 Blocked file types: `.exe`, `.scr`, `.cpl`, `.doc*`, `.jar`

## 🔑 Account uploads

Uploads are anonymous by default. To attach them to your account:

```bash
export CATBOX_USERHASH="your-userhash"
```

Temporary uploads are always anonymous. Never commit your userhash.

## 🔒 Privacy notes

- 🌍 Anyone who has a link can open the file.
- 🧹 `--strip` uploads a cleaned copy and leaves your original untouched. If it can't clean a file, that file is not uploaded.
- 🖼️ Supported: JPG, PNG, GIF, WebP, TIFF, HEIC, MP4, MOV, M4V, M4A.
- ⚠️ Stripping does not change what is visible or audible, or the filename. Some cameras also embed GPS tracks inside video streams that may survive.
- 🕘 History is stored locally in `~/.local/share/catbox/history.jsonl`, readable only by you.

## 🔁 About retries

A retry restarts the upload from the beginning. If the connection drops after the server received the file, retrying can create a duplicate.

---

<div align="center">

Unofficial tool, not affiliated with Catbox. Please follow Catbox's rules when uploading. 🐱

</div>
