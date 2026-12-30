"""Prepare editor audio independently of the speech model."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import wave


_PACKAGES = ("av==16.1.0", "numpy==2.5.5", "soxr==1.2.0")
_INSTALL_LOCK = threading.Lock()


def _copy_pcm(source, output):
    """Rebuild the header so that even WAVs with metadata start audio at byte 44."""
    try:
        recording = wave.open(str(source), "rb")
    except RuntimeError as exc:
        # wave raises an empty RuntimeError when a RIFF chunk points past its parent.
        raise ValueError("The WAV header is damaged. Choose the original audio file.") from exc
    except (wave.Error, EOFError):
        # Other containers, floating-point WAV, or a format this Python can't read.
        return False
    with recording:
        if recording.getparams()[:3] != (1, 2, 16000):
            return False
        remaining = recording.getnframes()
        if not remaining:
            raise ValueError("This recording is empty.")
        with wave.open(str(output), "wb") as out:
            out.setparams((1, 2, 16000, remaining, "NONE", "not compressed"))
            while remaining:
                count = min(remaining, 512 * 1024)
                block = recording.readframes(count)
                if len(block) != 2 * count:
                    raise ValueError("This recording is incomplete. Choose the original audio file.")
                out.writeframesraw(block)
                remaining -= count
    return True


def _decoder_python(progress):
    import runtime_setup as setup

    override = os.environ.get("CADENCE_PYTHON")
    if override:
        python = Path(override).expanduser().absolute()
        if not python.is_file() or not os.access(python, os.X_OK):
            raise ValueError("CADENCE_PYTHON must point to an executable Python interpreter.")
        return python

    home = Path(os.environ.get("CADENCE_HOME") or "~/.cadence").expanduser().resolve()
    runtime = home / "runtime"
    executable = "Scripts/python.exe" if setup.WINDOWS else "bin/python"
    installed = runtime / "aligner"
    if (installed / executable).is_file() and (installed / ".cadence-installed").is_file():
        return installed / executable

    # A timed import may be the first thing someone opens. Install only codecs,
    # keeping the model environment untouched, even if it is installing in parallel.
    venv = runtime / "playback"
    python = venv / executable
    marker = venv / ".cadence-installed"
    with _INSTALL_LOCK:
        if python.is_file() and marker.is_file() and marker.read_text() == " ".join(_PACKAGES):
            return python
        progress("Setting up audio playback…")
        runtime.mkdir(parents=True, mode=0o700, exist_ok=True)
        env = dict(os.environ, CADENCE_HOME=str(home), UV_PYTHON_INSTALL_DIR=str(runtime / "python"),
                   UV_CACHE_DIR=str(runtime / "cache"))
        uv = runtime / "tools" / ("uv.exe" if setup.WINDOWS else "uv")
        try:
            if not uv.is_file():
                launcher = (["cmd.exe", "/d", "/c", "call", "Start Cadence.bat"] if setup.WINDOWS
                            else ["/bin/sh", "start.sh"])
                setup._run([*launcher, "--ensure-uv"], env)
            if not python.is_file():
                setup._run([uv, "venv", "--no-config", "--managed-python", "--python", "3.12",
                            "--allow-existing", venv], env)
            setup._run([uv, "pip", "install", "--no-config", "--no-build", "--python", python,
                        *_PACKAGES], env)
        except RuntimeError as exc:
            raise ValueError("Could not install audio playback support. Check your connection and try again.") from exc
        marker.write_text(" ".join(_PACKAGES))
        return python


def prepare_playback(source: Path, output: Path, progress=None) -> None:
    """Write a standard 16 kHz mono PCM16 WAV. Leave existing playback intact on failure."""
    source, output = Path(source), Path(output)
    report = progress if progress is not None else lambda _: None
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".wav", delete=False) as f:
        temp = Path(f.name)
    try:
        if not _copy_pcm(source, temp):
            python = _decoder_python(report)
            report("Preparing audio…")
            result = subprocess.run(
                [python, "-I", "-X", "utf8", Path(__file__).resolve(), source, temp],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                text=True, encoding="utf8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode or temp.stat().st_size <= 44:
                lines = result.stderr.strip().splitlines()
                raise ValueError(lines[-1] if lines else "Could not decode this recording. Try a WAV file.")
        os.replace(temp, output)
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    # Under -I the app directory is deliberately absent from sys.path. Load our
    # own decoder by absolute path, leaving uploads and the working directory off it.
    import runpy

    decoder = runpy.run_path(str(Path(__file__).resolve().with_name("aligner.py")))
    try:
        audio = decoder["decode_audio"](Path(sys.argv[1]))
        decoder["write_playback"](Path(sys.argv[2]), audio)
    except Exception as error:
        sys.exit(decoder["message"](error))
