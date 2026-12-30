"""One local library, atomic edits, and a serial queue for memory-heavy model jobs."""
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import wave
import zipfile
import zlib

from aligner import windows_issue
from playback import prepare_playback

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get("CADENCE_HOME", "~/.cadence")).expanduser().resolve()
LANGUAGES = "auto ar de el en es fr it ja ko nl pl pt vi zh".split()
AUDIO = "wav mp3 m4a aac flac ogg opus mp4 webm aiff aif wma".split()
LIMIT = 2 * 1024**3
# A backup can contain both the original recording and the editor's WAV.
ARCHIVE_LIMIT = 2 * LIMIT + 65 * 1024**2
PROJECT_LIMIT = 64 * 1024**2
ACTIVE = {"aligning", "queued"}


class Conflict(Exception):
    pass


def bounded(value, limit, label):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Enter a valid {label} (up to {limit:,} characters).")
    return value.strip()


def checked_words(words, duration):
    if not isinstance(words, list) or not math.isfinite(duration) or duration < 0:
        raise ValueError("Invalid alignment.")
    last = 0.0
    out = []
    for w in words:
        start, end = float(w["start"]), float(w["end"])
        if not last <= start < end <= duration + 0.00051:
            raise ValueError("Word times must be in order and within the recording.")
        out.append(dict(text=bounded(w["text"], 20000, "word"), start=start, end=end))
        last = end
    return out


def language(code):
    if code not in LANGUAGES:
        raise ValueError("Choose a supported language.")
    return code


def metadata(data):
    return dict(name=bounded(data["name"], 160, "file name"),
                transcript=bounded(data["transcript"], 3_000_000, "transcript"),
                language=language(data.get("language", "en")))


def copy_exact(src, out, size, limit=LIMIT):
    if not 0 < size <= limit:
        raise ValueError("This project is empty or too large." if limit == ARCHIVE_LIMIT else
                         "Choose an audio file up to 2 GB.")
    while size:
        buf = src.read(min(1024**2, size))
        if not buf:
            raise ValueError("Upload was interrupted. Please try again.")
        out.write(buf)
        size -= len(buf)


def playback_duration(path):
    """Only serve the PCM format used by the waveform and sample-accurate preview."""
    try:
        with wave.open(str(path), "rb") as audio:
            frames = audio.getnframes()
            if (audio.getparams()[:3] == (1, 2, 16000) and frames > 0
                    and path.stat().st_size == 44 + frames * 2):
                return frames / 16000
    except (wave.Error, EOFError, RuntimeError):
        pass
    raise ValueError("The saved playback audio is incomplete or invalid.")


def read_archive_member(archive, name, folder):
    """Only copy specific app-controlled filenames. Read through EOF to check the ZIP CRC."""
    entry = archive.getinfo(name)
    if entry.file_size > LIMIT:
        raise ValueError("An audio file in this project exceeds 2 GB.")
    with archive.open(entry) as src, (folder / name).open("wb") as dest:
        copy_exact(src, dest, entry.file_size)


def restore_recording(archive, folder, source):
    """Recover from either copy of the audio when the other one is absent or damaged."""
    playback = folder / "playback.wav"
    errors = (zipfile.BadZipFile, RuntimeError, EOFError, KeyError, zlib.error, ValueError)
    original = source != "playback.wav"
    if original:
        try:
            read_archive_member(archive, source, folder)
        except errors:
            (folder / source).unlink(missing_ok=True)
            original = False
    try:
        read_archive_member(archive, "playback.wav", folder)
        duration = playback_duration(playback)
    except errors as exc:
        if not original:
            raise ValueError("No usable audio in this project. Try another .cadence copy.") from exc
        prepare_playback(folder / source, playback)
        duration = playback_duration(playback)
    return (source if original else "playback.wav"), duration


class Library:
    def __init__(self, root, seed=True, start=True):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.progress = {}
        self.jobs = queue.Queue()
        self.process = None
        self.engine = None
        self.index = {}
        for path in self.root.glob("*/project.json"):
            if not re.fullmatch("[0-9a-f]{32}", path.parent.name):
                continue
            project = self.read(path.parent.name)
            if project["status"] in ACTIVE:
                project.update(status="queued")
                self.save(project)
                self.jobs.put((project["id"], project["revision"]))
            else:
                self.index[project["id"]] = self.summary(project)
        marker = self.root / ".initialized"
        if seed and not marker.exists():
            if not self.index:
                sample = ROOT / "example"
                p = json.loads((sample / "sample.json").read_text(encoding="utf8"))
                p.update(sample=True, source="playback.wav", status="ready")
                self.add(p, lambda folder: shutil.copyfile(sample / "sample.wav", folder / "playback.wav"))
            marker.touch()
        if start:
            threading.Thread(target=self.worker, daemon=True).start()

    @staticmethod
    def summary(p):
        item = {k: p[k] for k in ("id", "name", "revision", "duration", "status", "updated",
                                 "sample", "language", "error", "warning")}
        return dict(item, count=len(p["words"]))

    def listing(self):
        with self.lock:
            rows = [dict(p, progress=self.progress.get(i, "")) for i, p in self.index.items()]
            return sorted(rows, key=lambda row: row["updated"], reverse=True)

    def read(self, key):
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            raise FileNotFoundError()
        with self.lock:
            data = json.loads((self.root / key / "project.json").read_text(encoding="utf8"))
            if key in self.index:
                data.update(status=self.index[key]["status"], error=self.index[key]["error"])
            return data

    def save(self, p):
        p["revision"] += 1
        p["updated"] = time.time()
        path = self.root / p["id"] / "project.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(p, ensure_ascii=False, allow_nan=False), encoding="utf8")
        os.replace(tmp, path)
        self.index[p["id"]] = self.summary(p)
        self.progress.pop(p["id"], None)
        return p

    def add(self, data, writer, key=None):
        key = key or uuid.uuid4().hex
        if not re.fullmatch("[0-9a-f]{32}", key):
            raise ValueError("Invalid import ID.")
        folder = self.root / key
        try:
            folder.mkdir()
        except FileExistsError as exc:
            raise Conflict("This import has already started. Check your library.") from exc
        project = dict(duration=0, words=[], sample=False, status="queued", unaligned=[], warning="",
                       error="", draft=None)
        project.update(data, id=key, revision=0)
        try:
            # Validation and any audio conversion happen before publishing this
            # project. A failed restore never changes an existing library entry.
            updates = writer(folder)
            if isinstance(updates, dict):
                project.update(updates)
            with self.lock:
                self.save(project)
                if project["status"] == "queued":
                    self.jobs.put((key, project["revision"]))
                return project
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def upload(self, info, stream, size, key=None):
        ext = str(info["ext"]).lower()
        if ext == "cadence":
            with tempfile.TemporaryFile(dir=self.root) as f:
                copy_exact(stream, f, size, ARCHIVE_LIMIT)
                f.seek(0)
                return self.restore(f, key)
        if ext not in AUDIO:
            raise ValueError("Choose a supported audio file.")
        # Consume the upload before validating its metadata. Closing the socket while
        # a browser is still sending audio can hide the actual validation error.
        source = "audio." + ext

        def write(folder):
            with (folder / source).open("wb") as f:
                copy_exact(stream, f, size)
            return metadata(info)

        return self.add({"source": source}, write, key)

    def restore(self, file, key=None):
        try:
            with zipfile.ZipFile(file) as archive:
                if archive.getinfo("project.json").file_size > PROJECT_LIMIT:
                    raise ValueError("The project metadata exceeds 64 MB.")
                data = json.loads(archive.read("project.json"))
                if not isinstance(data, dict):
                    raise ValueError("This project has invalid metadata.")
                source = data.get("source", "playback.wav")
                if source not in ["audio." + x for x in AUDIO] + ["playback.wav"]:
                    raise ValueError("This project references an unknown audio format.")
                p = metadata(data)
                # Older backups may lack optional diagnostics. Never accept a saved
                # id or revision as the identity of a new project.
                p.update(source=source, unaligned=[str(x) for x in data.get("unaligned") or []],
                         warning=str(data.get("warning") or ""))

                def write(folder):
                    if not data["words"]:
                        read_archive_member(archive, source, folder)
                        return dict(status="failed", error="This project has no timings. Review the transcript and align it.")
                    restored, duration = restore_recording(archive, folder, source)
                    warning = p["warning"]
                    if restored != source:
                        warning = (warning + " Recovered playback audio. The original recording was unavailable.").strip()
                    return dict(source=restored, duration=duration, words=checked_words(data["words"], duration),
                                status="ready", warning=warning)

                return self.add(p, write, key)
        except (zipfile.BadZipFile, RuntimeError, KeyError, EOFError, wave.Error, TypeError,
                json.JSONDecodeError, UnicodeDecodeError, zlib.error) as exc:
            raise ValueError("This .cadence file is incomplete or invalid. Try another copy or open the project from Library.") from exc

    def change(self, key, data):
        with self.lock:
            p = self.read(key)
            if p["revision"] != data["revision"]:
                raise Conflict("This file changed in another tab. Reopen it before editing.")
            op = data.get("action", "save")
            active = p["status"] in ACTIVE
            if op in ("delete", "cancel"):
                if self.process and self.process[0] == key:
                    self.process[1].terminate()
                if op == "delete":
                    shutil.rmtree(self.root / key)
                    self.index.pop(key)
                    self.progress.pop(key, None)
                    return {}
                if active:
                    p.update(status="ready" if p["words"] else "failed", draft=None,
                             error="" if p["words"] else "Alignment canceled.")
                    self.save(p)
                return p
            if active:
                raise Conflict("Wait for alignment to finish or cancel it first.")
            if op == "duplicate":
                new = dict(p, sample=False, name=p["name"][:155] + " copy")

                def write(folder):
                    for name in {p["source"], "playback.wav"}:
                        if (self.root / key / name).exists():
                            shutil.copyfile(self.root / key / name, folder / name)
                return self.add(new, write)
            if op == "align":
                draft = metadata(dict(data, name=p["name"]))
                if not p["words"]:
                    p.update(draft)
                p.update(status="queued", draft=draft, error="")
                self.save(p)
                self.jobs.put((key, p["revision"]))
                return p
            if op != "save":
                raise ValueError("Unknown edit.")
            if "name" in data:
                p["name"] = bounded(data["name"], 160, "file name")
            if "words" in data:
                if not data["words"]:
                    raise ValueError("Keep at least one word.")
                p["words"] = checked_words(data["words"], p["duration"])
                p["transcript"] = bounded(data["transcript"], 3_000_000, "transcript")
            return self.save(p)

    def current(self, key, revision):
        return self.index.get(key, {}).get("revision") == revision

    def worker(self):
        while True:
            try:
                idle = 5 if os.name == "nt" else 45
                key, rev = self.jobs.get(timeout=idle if self.engine else None)
            except queue.Empty:
                self.stop_engine()
                continue
            try:
                with self.lock:
                    if not self.current(key, rev):
                        continue
                    p = self.read(key)
                    p["status"] = "aligning"
                    self.index[key] = self.summary(p)
                    # Keep revision stable for cancel while queued or running.
                    self.progress[key] = "Preparing alignment…"
                self.run_job(p)
            except Exception as exc:
                self.stop_engine()
                with self.lock:
                    if self.current(key, rev):
                        err = windows_issue(exc) or str(exc).strip()[:900] or "Alignment failed. Check the recording and try again."
                        try:
                            p = self.read(key)
                            p.update(status="failed", error=err)
                            self.save(p)
                        except OSError as save_error:
                            print(f"Could not save alignment: {save_error}", flush=True)
                            self.index[key].update(status="failed", error=err)
            finally:
                self.process = None
                self.jobs.task_done()

    def stop_engine(self):
        if self.engine is None:
            return
        proc, log = self.engine
        self.engine = None
        with proc, log:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    def run_job(self, p):
        from runtime_setup import model_python
        key, rev = p["id"], p["revision"]
        folder = self.root / key
        spec = p["draft"] or p

        def report(msg):
            with self.lock:
                if self.current(key, rev):
                    self.progress[key] = msg

        python = model_python(report)
        with tempfile.TemporaryDirectory(dir=self.root, prefix=".working-") as tmp:
            work = Path(tmp)
            text = work / "transcript.txt"
            output = work / "result.json"
            text.write_text(spec["transcript"], encoding="utf8")
            env = dict(os.environ, PYTHONUTF8="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1")
            env.setdefault("HF_HOME", str(HOME / "models"))
            with self.lock:
                if not self.current(key, rev):
                    return
                if not self.engine or self.engine[0].poll() is not None:
                    self.stop_engine()
                    log = tempfile.TemporaryFile(dir=self.root, mode="w+", encoding="utf8", errors="replace")
                    proc = subprocess.Popen([str(python), "-I", "-X", "utf8", "-u", str(ROOT / "aligner.py"), "--serve"],
                                            stdout=subprocess.PIPE, stdin=subprocess.PIPE, stderr=log,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                            text=True, encoding="utf8", env=env)
                    self.engine = (proc, log)
                proc, log = self.engine
                self.process = (key, proc)
            request = [str(folder / p["source"]), spec["language"], str(text), str(output)]
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            for line in proc.stdout:
                if line.strip() == "DONE":
                    break
                if line.startswith("ERROR "):
                    raise ValueError(line[6:].strip())
                if line.strip():
                    report(line.strip()[:250])
            else:
                log.seek(0)
                lines = log.read().strip().splitlines()
                code = proc.wait() & 0xffffffff
                reason = windows_issue(" ".join(lines[-12:]) + f" 0x{code:08x}")
                raise ValueError(reason or (lines[-1] if lines else "Alignment stopped. Check available memory and retry."))
            result = json.loads(output.read_text(encoding="utf8"))
            words = checked_words(result["words"], result["duration"])
            if not words:
                raise ValueError("No words could be timed. Check the transcript and language.")
            with self.lock:
                if not self.current(key, rev):
                    return
                if p["source"] != "playback.wav":
                    os.replace(work / "playback.wav", folder / "playback.wav")
                p.update(status="ready", draft=None, transcript=spec["transcript"], language=spec["language"],
                         words=words, duration=result["duration"], warning=result["warning"],
                         unaligned=result["unaligned"], error="")
                self.save(p)
