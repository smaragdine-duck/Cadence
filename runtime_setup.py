"""Install the local CPU alignment runtime on demand. The UI only needs Python."""

import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from typing import Callable


APP = Path(__file__).resolve().parent
REQUIREMENTS = APP / "model-requirements.txt"
WINDOWS = sys.platform == "win32"


def _check_platform():
    machine = platform.machine().lower()
    if sys.platform == "darwin":
        if machine != "arm64" or int(platform.mac_ver()[0].split(".")[0]) < 14:
            raise RuntimeError("Local alignment on Mac requires Apple silicon and macOS 14 or later.")
    elif WINDOWS:
        if machine not in ("amd64", "x86_64"):
            raise RuntimeError("Local alignment on Windows requires a 64-bit Intel or AMD processor.")
    elif sys.platform != "linux" or machine not in ("x86_64", "aarch64"):
        raise RuntimeError("Automatic alignment setup supports 64-bit Windows, macOS and Linux.")


def _run(args, env):
    try:
        subprocess.run(args, cwd=APP, env=env, check=True, stdin=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(
            "Couldn’t set up local alignment. Check your internet connection "
            "and free disk space, then try again."
        ) from exc


def model_python(progress: Callable[[str], None]) -> Path:
    """Called from the serial alignment queue. Never install into the user's Python."""
    override = os.environ.get("CADENCE_PYTHON")
    if override:
        python = Path(override).expanduser().absolute()  # Keep virtual environment symlinks.
        if not python.is_file() or not os.access(python, os.X_OK):
            raise RuntimeError("CADENCE_PYTHON must point to an executable Python interpreter.")
        return python

    home = Path(os.environ.get("CADENCE_HOME") or "~/.cadence").expanduser().resolve()
    runtime = home / "runtime"
    venv = runtime / "aligner"
    python = venv / ("Scripts/python.exe" if WINDOWS else "bin/python")
    marker = venv / ".cadence-installed"
    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if python.is_file() and marker.is_file() and marker.read_text() == digest:
        return python

    _check_platform()
    runtime.mkdir(parents=True, mode=0o700, exist_ok=True)
    if shutil.disk_usage(runtime).free < 4_000_000_000:
        raise RuntimeError("Free up at least 4 GB of disk space for the first alignment, then try again.")

    env = {
        **os.environ,
        "CADENCE_HOME": str(home),
        "UV_PYTHON_INSTALL_DIR": str(runtime / "python"),
        "UV_CACHE_DIR": str(runtime / "cache"),
    }
    uv = runtime / "tools" / ("uv.exe" if WINDOWS else "uv")
    if not uv.is_file():
        progress("Downloading the setup tool…")
        # Reuse the same checksum-verified bootstrap as a machine without Python.
        launcher = ["cmd.exe", "/d", "/c", "call", "Start Cadence.bat"] if WINDOWS else ["/bin/sh", "start.sh"]
        _run([*launcher, "--ensure-uv"], env)
    if not python.is_file():
        progress("Preparing local alignment…")
        _run([uv, "venv", "--no-config", "--managed-python", "--python", "3.12", "--allow-existing", venv], env)
    progress("Installing alignment software. This can take a few minutes…")
    # On Linux and Windows the PyTorch CPU index avoids downloading CUDA.
    backend = [] if sys.platform == "darwin" else ["--torch-backend", "cpu"]
    _run([uv, "pip", "install", "--no-config", "--no-build", "--python", python,
          *backend, "--requirements", REQUIREMENTS], env)
    marker.write_text(digest)
    return python
