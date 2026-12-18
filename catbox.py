#!/usr/bin/env python3
"""catbox: upload files to https://catbox.moe from the terminal.

The interface goes to stderr and only the resulting links go to stdout,
so `url=$(catbox clip.mp4)` works. Standard library only; exiftool and a
screenshot or clipboard tool are needed only for --strip, --shot and --clip.
"""

from __future__ import annotations

import argparse
import http.client
import itertools
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

VERSION = "1.1"
API_URL = "https://catbox.moe/user/api.php"
TEMP_API_URL = "https://litterbox.catbox.moe/resources/internals/api.php"
TEMP_TIMES = ("1h", "12h", "24h", "72h")
MIB = 1024 * 1024
MAX_SIZE = 200 * MIB
MAX_GIF_SIZE = 20 * MIB
MAX_TEMP_SIZE = 1024 * MIB
BLOCKED = {".exe", ".scr", ".cpl", ".jar"}  # plus anything starting with .doc
CHUNK = 64 * 1024
# PDF is left out on purpose: exiftool's PDF edits can be undone.
STRIPPABLE = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".tif", ".tiff",
              ".heic", ".mp4", ".mov", ".m4v", ".m4a"}
DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
HISTORY = DATA_HOME / "catbox" / "history.jsonl"
CLIP_IMAGES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
               "image/gif": ".gif", "image/bmp": ".bmp"}
CLIP_FILE_LISTS = ("text/uri-list", "x-special/gnome-copied-files")

# ── Tokyo Night ──────────────────────────────────────────────────────────────
COLOR = sys.stderr.isatty() and "NO_COLOR" not in os.environ


def rgb(hex_code: str) -> str:
    if not COLOR:
        return ""
    r, g, b = (int(hex_code[i:i + 2], 16) for i in (0, 2, 4))
    return f"\033[38;2;{r};{g};{b}m"


BLUE, CYAN, PURPLE = rgb("7aa2f7"), rgb("7dcfff"), rgb("bb9af7")
GREEN, RED, YELLOW = rgb("9ece6a"), rgb("f7768e"), rgb("e0af68")
FG, SOFT = rgb("c0caf5"), rgb("a9b1d6")
BOLD = "\033[1m" if COLOR else ""
RESET = "\033[0m" if COLOR else ""
LIVE = sys.stderr.isatty()


def say(text: str = "") -> None:
    print(text, file=sys.stderr, flush=True)


def redraw(text: str) -> None:
    if LIVE:
        sys.stderr.write(f"\r\033[2K{text}")
        sys.stderr.flush()


def clear_line() -> None:
    redraw("")


def human(n: float) -> str:
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def clean(text: str) -> str:
    """Strip control characters so names and server text can't alter the terminal."""
    return "".join(c if c.isprintable() else "?" for c in text)


def banner() -> None:
    say()
    say(f"  {PURPLE}{BOLD}▲ catbox{RESET}  {SOFT}terminal uploader v{VERSION}{RESET}")
    say(f"  {BLUE}{'─' * 46}{RESET}")
    say(f"  {SOFT}max 200 MB · GIFs under 20 MB · --temp up to 1 GB{RESET}")
    say(f"  {SOFT}blocked: .exe .scr .cpl .doc* .jar{RESET}")
    say()


# ── Validation ───────────────────────────────────────────────────────────────
class UploadError(Exception):
    pass


class TransientError(UploadError):
    """A failure that is worth retrying."""


def validate(path: Path, temp: str = "") -> int:
    """Return the file size, or raise UploadError if catbox won't accept it."""
    if not path.exists():
        raise UploadError("file not found")
    if not path.is_file():
        raise UploadError("not a regular file")

    ext = path.suffix.lower()
    if ext in BLOCKED or ext.startswith(".doc"):
        raise UploadError(f"{ext} files are not allowed")

    size = path.stat().st_size
    if size == 0:
        raise UploadError("file is empty")
    if temp:
        if size > MAX_TEMP_SIZE:
            raise UploadError(f"{human(size)} is over the 1 GB temporary limit")
        return size
    if size > MAX_SIZE:
        raise UploadError(f"{human(size)} is over the 200 MB limit (try --temp)")

    with path.open("rb") as fh:
        is_gif = ext == ".gif" or fh.read(6) in (b"GIF87a", b"GIF89a")
    if is_gif and size >= MAX_GIF_SIZE:
        raise UploadError(f"GIF is {human(size)}, it must be under 20 MB")
    return size


# ── Upload ───────────────────────────────────────────────────────────────────
def progress(sent: int, total: int, started: float) -> None:
    elapsed = max(time.monotonic() - started, 1e-6)
    speed = sent / elapsed
    frac = sent / total
    eta = int((total - sent) / speed) if speed else 0
    columns = shutil.get_terminal_size().columns
    width = max(10, min(30, columns - 48))
    filled = int(width * frac)
    bar = f"{CYAN}{'━' * filled}{BLUE}{'─' * (width - filled)}"
    redraw(
        f"  {bar}{RESET} {FG}{BOLD}{frac:>4.0%}{RESET} "
        f"{SOFT}{human(speed)}/s · {eta // 60}:{eta % 60:02d} left{RESET}"
    )


class Spinner:
    """Animate while catbox processes the file after the bytes are sent."""

    def __init__(self, label: str):
        self.label = label
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        for frame in itertools.cycle("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"):
            redraw(f"  {PURPLE}{frame}{RESET} {SOFT}{self.label}{RESET}")
            if self.done.wait(0.08):
                break

    def __enter__(self):
        if LIVE:
            self.thread.start()
        return self

    def __exit__(self, *_):
        self.done.set()
        if LIVE:
            self.thread.join()
        clear_line()


def upload(path: Path, size: int, userhash: str, temp: str = "") -> str:
    boundary = uuid.uuid4().hex
    filename = clean(path.name).replace('"', "_")

    fields = {"reqtype": "fileupload"}
    if temp:
        fields["time"] = temp
    elif userhash:
        fields["userhash"] = userhash
    head = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
        for k, v in fields.items()
    )
    head += (
        f"--{boundary}\r\nContent-Disposition: form-data; "
        f'name="fileToUpload"; filename="{filename}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    )
    head_bytes = head.encode()
    tail_bytes = f"\r\n--{boundary}--\r\n".encode()

    url = urlsplit(TEMP_API_URL if temp else API_URL)
    conn = http.client.HTTPSConnection(url.netloc, timeout=300)
    try:
        conn.putrequest("POST", url.path)
        conn.putheader("User-Agent", f"catbox-cli/{VERSION}")
        conn.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
        conn.putheader("Content-Length", str(len(head_bytes) + size + len(tail_bytes)))
        conn.endheaders()
        conn.send(head_bytes)

        sent, started, last = 0, time.monotonic(), 0.0
        with path.open("rb") as fh:
            while sent < size:
                chunk = fh.read(min(CHUNK, size - sent))
                if not chunk:
                    raise UploadError("file changed while uploading")
                conn.send(chunk)
                sent += len(chunk)
                if time.monotonic() - last > 0.1 or sent == size:
                    progress(sent, size, started)
                    last = time.monotonic()
        conn.send(tail_bytes)

        with Spinner("waiting for catbox…"):
            response = conn.getresponse()
            body = response.read().decode("utf-8", "replace").strip()
    except (OSError, http.client.HTTPException) as exc:
        clear_line()
        raise TransientError(f"network error: {exc}") from exc
    finally:
        conn.close()

    if response.status != 200 or not body.startswith("https://"):
        reason = clean(body[:200]) or response.reason
        kind = TransientError if response.status >= 500 or response.status == 429 else UploadError
        raise kind(f"server replied {response.status}: {reason}")
    return clean(body)


def upload_with_retry(path: Path, size: int, userhash: str, temp: str, retries: int) -> str:
    for attempt in range(retries + 1):
        try:
            return upload(path, size, userhash, temp)
        except TransientError as exc:
            if attempt == retries:
                raise
            delay = 2 ** (attempt + 1)
            clear_line()
            say(f"  {YELLOW}↻ {exc}{RESET}")
            say(f"  {SOFT}retry {attempt + 1}/{retries} in {delay}s{RESET}")
            time.sleep(delay)
    raise AssertionError("unreachable")


# ── Metadata ─────────────────────────────────────────────────────────────────
def strip_metadata(path: Path, workdir: Path) -> Path:
    """Write a metadata-free copy into workdir. The original is never touched."""
    if not shutil.which("exiftool"):
        raise UploadError("--strip needs exiftool (sudo dnf install perl-Image-ExifTool)")
    if path.suffix.lower() not in STRIPPABLE:
        raise UploadError(f"can't strip metadata from {path.suffix or 'this'} files, not uploaded")
    out = Path(tempfile.mkdtemp(dir=workdir)) / path.name
    result = subprocess.run(
        ["exiftool", "-q", "-all=", "-tagsfromfile", "@", "-Orientation",
         "-ColorSpaceTags", "-o", str(out), str(path.resolve())],
        capture_output=True, text=True, errors="replace",
    )
    if result.returncode != 0 or not out.is_file():
        lines = result.stderr.strip().splitlines()
        reason = clean(lines[0]) if lines else "exiftool failed"
        raise UploadError(f"metadata not removed, so not uploaded: {reason}")
    return out


# ── Screenshot ───────────────────────────────────────────────────────────────
def take_screenshot(workdir: Path) -> Path:
    """Let the user select a screen region and save it as a PNG."""
    out = workdir / time.strftime("screenshot-%Y%m%d-%H%M%S.png")
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    wayland = bool(os.environ.get("WAYLAND_DISPLAY"))

    tools = []
    if "kde" in desktop:
        tools.append("spectacle")
    if wayland and "gnome" not in desktop:
        tools.append("grim")
    if not wayland:
        tools.append("maim")
    tools += ["flameshot", "gnome-screenshot"]

    for tool in tools:
        if not shutil.which(tool) or (tool == "grim" and not shutil.which("slurp")):
            continue
        say(f"  {CYAN}⌖ select a region{RESET} {SOFT}({tool}){RESET}")
        quiet = {"stderr": subprocess.DEVNULL}
        if tool == "spectacle":
            subprocess.run([tool, "-r", "-b", "-n", "-o", str(out)], **quiet)
        elif tool == "grim":
            area = subprocess.run(["slurp"], capture_output=True, text=True)
            if area.returncode == 0:
                subprocess.run([tool, "-g", area.stdout.strip(), str(out)], **quiet)
        elif tool == "maim":
            subprocess.run([tool, "-s", str(out)], **quiet)
        elif tool == "flameshot":
            image = subprocess.run([tool, "gui", "--raw"], stdout=subprocess.PIPE, **quiet)
            if image.stdout.startswith(b"\x89PNG"):
                out.write_bytes(image.stdout)
        else:
            subprocess.run([tool, "-a", "-f", str(out)], **quiet)

        if out.is_file() and out.stat().st_size:
            return out
        raise UploadError("screenshot cancelled or failed")
    raise UploadError("no screenshot tool found (install flameshot, spectacle, grim+slurp or maim)")


# ── Clipboard ────────────────────────────────────────────────────────────────
def clipboard_files(workdir: Path) -> list[Path]:
    """Return the clipboard's contents as files: copied files, else an image saved into workdir."""
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        list_cmd = ["wl-paste", "--list-types"]

        def read_cmd(mime: str) -> list[str]:
            return ["wl-paste", "--no-newline", "--type", mime]
    elif os.environ.get("DISPLAY") and shutil.which("xclip"):
        list_cmd = ["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"]

        def read_cmd(mime: str) -> list[str]:
            return ["xclip", "-selection", "clipboard", "-t", mime, "-o"]
    else:
        raise UploadError("--clip needs wl-clipboard (Wayland) or xclip (X11)")

    def read(cmd: list[str]) -> bytes:
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError) as exc:
            raise UploadError(f"couldn't read the clipboard: {exc}") from exc
        return result.stdout if result.returncode == 0 else b""

    types = set(read(list_cmd).decode("utf-8", "replace").split())

    # Files copied in a file manager: upload the originals, not a thumbnail.
    for kind in CLIP_FILE_LISTS:
        if kind in types:
            lines = read(read_cmd(kind)).decode("utf-8", "replace").splitlines()
            paths = [Path(unquote(urlsplit(line.strip()).path))
                     for line in lines if line.strip().startswith("file://")]
            if paths:
                return paths

    mime = next((m for m in CLIP_IMAGES if m in types), None)
    if mime:
        data = read(read_cmd(mime))
        if data:
            out = workdir / (time.strftime("clipboard-%Y%m%d-%H%M%S") + CLIP_IMAGES[mime])
            out.write_bytes(data)
            return [out]

    raise UploadError("nothing to upload on the clipboard (copy an image or a file first)")


# ── History ──────────────────────────────────────────────────────────────────
def remember(name: str, link: str, size: int, temp: str) -> None:
    now = int(time.time())
    entry = {"time": now, "name": name, "link": link, "size": size,
             "expires": now + int(temp[:-1]) * 3600 if temp else None}
    try:
        HISTORY.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(HISTORY, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError as exc:
        say(f"  {YELLOW}couldn't save history: {exc}{RESET}")


def show_history(query: str = "", limit: int = 20) -> int:
    try:
        lines = HISTORY.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        lines = []
    except OSError as exc:
        say(f"  {RED}✗ can't read history: {exc}{RESET}")
        return 1

    rows = []
    for line in lines:
        try:
            e = json.loads(line)
            row = (e["time"], clean(e["name"]), clean(e["link"]), e["size"], e["expires"])
        except (ValueError, KeyError, TypeError):
            continue
        if query.lower() in f"{row[1]} {row[2]}".lower():
            rows.append(row)

    if not rows:
        say(f"  {SOFT}no uploads found{RESET}")
        say()
        return 0

    pretty = sys.stdout.isatty()
    for stamp, name, link, size, expires in rows[-limit:] if pretty else rows:
        date = time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))
        if not pretty:
            print(date, name, link, sep="\t")
            continue
        note = ""
        if expires:
            left = expires - time.time()
            if left <= 0:
                note = f" {RED}expired{RESET}"
            else:
                note = f" {YELLOW}expires in {int(left // 3600)}h {int(left % 3600 // 60)}m{RESET}"
        print(f"  {FG}{BOLD}{name}{RESET} {SOFT}{human(size)} · {date}{RESET}{note}")
        print(f"  {CYAN}{link}{RESET}\n")
    return 0


# ── Extras ───────────────────────────────────────────────────────────────────
def copy_to_clipboard(text: str) -> bool:
    if os.environ.get("WAYLAND_DISPLAY"):
        commands = [["wl-copy"]]
    elif os.environ.get("DISPLAY"):
        commands = [["xclip", "-selection", "clipboard"], ["xsel", "-ib"]]
    else:
        commands = [["pbcopy"]]
    for cmd in commands:
        if shutil.which(cmd[0]):
            try:
                subprocess.run(
                    cmd, input=text.encode(), check=True, timeout=5,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return True
            except (OSError, subprocess.SubprocessError):
                continue
    return False


def parse_paths(line: str) -> list[Path]:
    """Handle typed, quoted and drag-and-dropped paths (including file:// URIs)."""
    # A single unquoted path containing spaces
    if Path(line).expanduser().is_file():
        return [Path(line).expanduser()]
    try:
        parts = shlex.split(line)
    except ValueError:
        parts = [line]
    paths = []
    for part in parts:
        if part.startswith("file://"):
            part = unquote(urlsplit(part).path)
        paths.append(Path(part).expanduser())
    return paths


def run(paths: list[Path], opts: argparse.Namespace) -> int:
    links, failed = [], 0
    for index, path in enumerate(paths, 1):
        count = f"{SOFT}[{index}/{len(paths)}]{RESET} " if len(paths) > 1 else ""
        name = clean(path.name or str(path))
        try:
            with tempfile.TemporaryDirectory(prefix="catbox-") as workdir:
                size = validate(path, opts.temp)
                source = path
                if opts.strip:
                    source = strip_metadata(path, Path(workdir))
                    size = validate(source, opts.temp)
                note = f" · metadata stripped" if opts.strip else ""
                note += f" · expires in {opts.temp}" if opts.temp else ""
                say(f"  {count}{BLUE}●{RESET} {FG}{BOLD}{name}{RESET} {SOFT}{human(size)}{note}{RESET}")
                started = time.monotonic()
                link = upload_with_retry(source, size, opts.userhash, opts.temp, opts.retries)
        except (UploadError, OSError) as exc:
            clear_line()
            say(f"  {count}{RED}✗ {name}{RESET} {YELLOW}{exc}{RESET}")
            say()
            failed += 1
            continue

        remember(path.name, link, size, opts.temp)
        links.append(link)
        say(f"  {GREEN}✓ uploaded{RESET} {SOFT}in {time.monotonic() - started:.1f}s{RESET}")
        if sys.stdout.isatty():
            sys.stderr.write("  ")
            sys.stderr.flush()
            print(f"{CYAN}{BOLD}{link}{RESET}", flush=True)
        else:
            print(link, flush=True)
        say()

    if links and not opts.no_copy and copy_to_clipboard("\n".join(links)):
        noun = "link" if len(links) == 1 else f"{len(links)} links"
        say(f"  {GREEN}⧉ {noun} copied to clipboard{RESET}")
        say()
    return 1 if failed else 0


def shoot(opts: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="catbox-shot-") as workdir:
        try:
            shot = take_screenshot(Path(workdir))
        except (UploadError, OSError) as exc:
            say(f"  {RED}✗ {exc}{RESET}")
            say()
            return 1
        return run([shot], opts)


def paste(opts: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="catbox-clip-") as workdir:
        try:
            files = clipboard_files(Path(workdir))
        except (UploadError, OSError) as exc:
            say(f"  {RED}✗ {exc}{RESET}")
            say()
            return 1
        return run(files, opts)


def interactive(opts: argparse.Namespace) -> int:
    try:
        import readline  # noqa: F401  (line editing for input)
    except ImportError:
        pass
    say(f"  {FG}Drag files here or type their paths.{RESET}")
    say(f"  {SOFT}:shot screenshot · :clip clipboard · :history recent uploads · q quit{RESET}")
    say()
    while True:
        sys.stderr.write(f"  {PURPLE}❯{RESET} ")
        sys.stderr.flush()
        try:
            line = input().strip()
        except EOFError:
            say()
            return 0
        if line.lower() in {"q", "quit", "exit"}:
            return 0
        if line:
            say()
            if line == ":shot":
                shoot(opts)
            elif line == ":clip":
                paste(opts)
            elif line == ":history":
                show_history()
            else:
                run(parse_paths(line), opts)


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="catbox",
        description="Upload files to catbox.moe. Run with no files for interactive mode.",
    )
    parser.add_argument("files", nargs="*", type=Path, help="files to upload")
    parser.add_argument("-s", "--shot", action="store_true", help="screenshot a region and upload it")
    parser.add_argument("-c", "--clip", action="store_true", help="upload the image or files on the clipboard")
    parser.add_argument(
        "-t", "--temp", choices=TEMP_TIMES, default="", metavar="TIME",
        help="temporary Litterbox link: 1h, 12h, 24h or 72h (up to 1 GB)",
    )
    parser.add_argument("-x", "--strip", action="store_true", help="remove metadata first (needs exiftool)")
    parser.add_argument(
        "-H", "--history", nargs="?", const="", metavar="SEARCH",
        help="list past uploads, optionally filtered",
    )
    parser.add_argument("-r", "--retries", type=int, default=3, help="retries on network errors (default: 3)")
    parser.add_argument(
        "-u", "--userhash", default=os.environ.get("CATBOX_USERHASH", ""),
        help="account userhash (default: $CATBOX_USERHASH, otherwise anonymous)",
    )
    parser.add_argument("-n", "--no-copy", action="store_true", help="don't copy links")
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {VERSION}")
    args = parser.parse_args()
    args.retries = max(0, args.retries)

    try:
        if args.history is not None:
            return show_history(args.history)
        banner()
        status = shoot(args) if args.shot else 0
        if args.clip:
            status = paste(args) or status
        if args.files:
            return run(args.files, args) or status
        if args.shot or args.clip:
            return status
        if not sys.stdin.isatty():
            parser.error("no files given")
        return interactive(args)
    except KeyboardInterrupt:
        clear_line()
        say(f"\n  {YELLOW}cancelled{RESET}")
        return 130


if __name__ == "__main__":
    sys.exit(main())
