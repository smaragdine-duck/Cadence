"""Local export and portable Cadence files. Times are seconds in memory."""
import csv
import io
import json
import re
import shutil
import zipfile
from pathlib import Path

FORMATS = {"csv", "json", "srt", "vtt", "txt", "cadence"}
PORTABLE_FIELDS = ("name", "language", "duration", "transcript", "words", "unaligned", "warning")


def archive_entry(name):
    """Use ZIP's fixed epoch and portable attributes, independent of the host."""
    entry = zipfile.ZipInfo(name)
    entry.create_system = 0
    entry.external_attr = 0x20
    return entry


def _store_recording(archive, folder, name):
    entry = archive_entry(name)
    path = folder / name
    entry.file_size = path.stat().st_size
    with path.open("rb") as source, archive.open(entry, "w") as target:
        shutil.copyfileobj(source, target, length=1024**2)


def stamp(seconds, vtt=False):
    minutes, ms = divmod(round(seconds * 1000), 60_000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{ms//1000:02}{'.' if vtt else ','}{ms%1000:03}"


def join_text(words, language):
    if language in ("ja", "zh"):
        return "".join(w["text"] for w in words)
    return " ".join(w["text"] for w in words)


def cues(words, grouped):
    group = []
    for word in words:
        if group and (word["end"] - group[0]["start"] > 5 or
                      word["start"] - group[-1]["end"] > 0.7 or
                      sum(len(w["text"]) + 1 for w in group) + len(word["text"]) > 42):
            yield group
            group = []
        group.append(word)
        if not grouped or re.search(r'[.?!。？！]["”’]*$', word["text"]):
            yield group
            group = []
    if group:
        yield group


def encode(project, fmt, grouped):
    words = project["words"]
    if fmt == "json":
        return json.dumps({k: project[k] for k in PORTABLE_FIELDS}, ensure_ascii=False, indent=2).encode()
    if fmt == "txt":
        return project["transcript"].encode()
    if fmt == "csv":
        file = io.StringIO(newline="")
        writer = csv.writer(file)
        writer.writerow(["word", "start_seconds", "end_seconds"])
        for w in words:
            text = w["text"]
            if text.startswith(("=", "+", "-", "@", "\t", "\r")):
                text = "'" + text
            writer.writerow([text, f'{w["start"]:.3f}', f'{w["end"]:.3f}'])
        return file.getvalue().encode("utf-8-sig")
    if fmt not in {"vtt", "srt"}:
        raise ValueError("Choose an export format.")
    vtt = fmt == "vtt"
    lines = ["WEBVTT", ""] if vtt else []
    for i, group in enumerate(cues(words, grouped), 1):
        if not vtt:
            lines.append(str(i))
        lines.append(f'{stamp(group[0]["start"], vtt)} --> {stamp(group[-1]["end"], vtt)}')
        text = join_text(group, project["language"])
        lines.extend([text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), ""])
    return ("\n".join(lines) + "\n").encode()


def file_name(name):
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:100] or "Untitled"
    if re.match(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", clean, re.IGNORECASE):
        clean = "_" + clean
    return clean


def export_file(handle, root: Path, projects, fmt, grouped):
    """Write to a seekable temporary file so a large archive stays off the heap."""
    if fmt not in FORMATS:
        raise ValueError("Choose an export format.")
    if any(not p["words"] for p in projects) and fmt not in ("cadence", "txt", "json"):
        raise ValueError("Only aligned files can be exported in this format.")

    def write_one(out, p):
        if fmt == "cadence":
            with zipfile.ZipFile(out, "w") as z:
                # Never include local IDs, timestamps, drafts or diagnostic paths.
                data = {key: p[key] for key in (*PORTABLE_FIELDS, "source")}
                z.writestr(archive_entry("project.json"), json.dumps(data, ensure_ascii=False))
                folder = root / p["id"]
                _store_recording(z, folder, p["source"])
                if p["words"] and p["source"] != "playback.wav":
                    _store_recording(z, folder, "playback.wav")
        else:
            out.write(encode(p, fmt, grouped))

    if len(projects) == 1:
        write_one(handle, projects[0])
        return file_name(projects[0]["name"]) + "." + fmt
    with zipfile.ZipFile(handle, "w") as archive:
        used = set()
        for p in projects:
            base = file_name(p["name"])
            name = base + "." + fmt
            i = 2
            while name.casefold() in used:
                name = f"{base} ({i}).{fmt}"
                i += 1
            used.add(name.casefold())
            with archive.open(archive_entry(name), "w", force_zip64=True) as out:
                write_one(out, p)
    return "Cadence exports.zip"
