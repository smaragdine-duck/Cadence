"""Build the browser edition using only files explicitly listed below."""
from base64 import b64encode
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from exports import archive_entry

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "dist" / "Cadence-Local.zip"
FOLDER = "Cadence Local"
FILES = [
    "Start Cadence.bat", "start.sh", "model-requirements.txt", "runtime_setup.py",
    "server.py", "library.py", "aligner.py", "exports.py", "playback.py",
    "example/sample.wav", "example/sample.json", "example/SOURCE.md",
    "web/index.html", "web/style.css", "web/import.css", "web/dialog.js", "web/app.js",
    "web/timeline.js", "web/common.js", "web/desktop.js", "web/import.js", "web/timing.js", "web/icons.svg",
    "web/cadence.svg", "web/cadence-symbol.svg", "web/Lucide-LICENSE.txt",
    "web/ClashGrotesk-Variable.woff2", "web/ClashGrotesk-LICENSE.txt",
]


def launcher():
    """Share the browser guide between a GitHub source download and the smaller ZIP."""
    page = (ROOT / "Open Cadence.html").read_text(encoding="utf8")
    for asset, mime in [("cadence.svg", "image/svg+xml"), ("ClashGrotesk-Variable.woff2", "font/woff2")]:
        url = "data:" + mime + ";base64," + b64encode((ROOT / "web" / asset).read_bytes()).decode("ascii")
        page = page.replace("./web/" + asset, url)
    page = page.replace("./start.sh", "./app/start.sh").replace(
        "from the Cadence folder", "from the <strong>app</strong> folder")
    return page.encode("utf8")


def contents():
    yield "Open Cadence.html", launcher()
    yield "Guide.txt", (ROOT / "Start here.txt").read_bytes()
    yield "Start Cadence.bat", b'@echo off\r\ncd /d "%~dp0app" || exit /b 1\r\n"Start Cadence.bat"\r\n'
    for name in FILES:
        yield "app/" + name, (ROOT / name).read_bytes()


def verify():
    with ZipFile(OUT) as z:
        wanted = {f"{FOLDER}/{name}": data for name, data in contents()}
        if z.testzip() or sorted(z.namelist()) != sorted(wanted):
            raise ValueError("Rebuild Cadence-Local.zip to update its files.")
        for name, data in wanted.items():
            if z.read(name) != data:
                raise ValueError(f"Rebuild Cadence-Local.zip after changes to {name}.")


def build():
    OUT.parent.mkdir(exist_ok=True)
    with ZipFile(OUT, "w") as z:
        for name, data in contents():
            item = archive_entry(f"{FOLDER}/{name}")
            z.writestr(item, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    verify()
    print(f"{OUT.relative_to(ROOT)} ({OUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build()
