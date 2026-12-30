"""Exercise the local editor's storage, queue and HTTP API without loading the model."""

import csv
import http.client
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import socket
from subprocess import Popen
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave
from zipfile import ZipFile

from exports import encode, export_file
from library import Conflict, Library
from server import Handler


def wav():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(bytes(32000))
    return stream.getvalue()


AUDIO = wav()
INFO = dict(name="Café", ext="wav", language="fr", transcript="Très bien.")
WORDS = [dict(text="Très", start=0.1, end=0.35), dict(text="bien.", start=0.4, end=0.875)]


def backup(*, missing=(), damaged=(), words=WORDS):
    """Small, portable project. Damage stored bytes without updating their ZIP CRC."""
    data = dict(INFO, source="audio.wav", words=words, id="f" * 32, revision=15)
    members = {"project.json": json.dumps(data).encode(), "audio.wav": AUDIO, "playback.wav": AUDIO}
    stream = io.BytesIO()
    offsets = []
    with ZipFile(stream, "w") as archive:
        for name, content in members.items():
            if name not in missing:
                archive.writestr(name, content)
                if name in damaged:
                    offsets.append(stream.tell() - 1)
    result = bytearray(stream.getvalue())
    for offset in offsets:
        result[offset] ^= 1
    return bytes(result)


class LibraryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.lib = Library(self.root, seed=False, start=False)

    def ready(self, name="Café"):
        def write(folder):
            (folder / "audio.wav").write_bytes(AUDIO)
            (folder / "playback.wav").write_bytes(AUDIO)

        data = dict(INFO, name=name, status="ready", duration=1, words=WORDS, source="audio.wav")
        return self.lib.add(data, write)

    def test_edit_duplicate_delete_and_reopen(self):
        p = self.ready()
        saved = self.lib.change(p["id"], dict(revision=p["revision"], name="Lecture",
                                              words=WORDS[:1], transcript="Très"))
        with self.assertRaises(Conflict):
            self.lib.change(p["id"], dict(revision=p["revision"], name="Stale tab"))
        self.assertEqual(self.lib.read(p["id"]), saved)
        self.assertEqual(self.lib.listing()[0]["count"], 1)
        copy = self.lib.change(p["id"], dict(revision=saved["revision"], action="duplicate"))
        self.lib.change(p["id"], dict(revision=saved["revision"], action="delete"))
        reopened = Library(self.root, seed=False, start=False)
        self.assertFalse((self.root / p["id"]).exists())
        self.assertEqual([row["id"] for row in reopened.listing()], [copy["id"]])
        self.assertEqual(reopened.read(copy["id"])["words"], WORDS[:1])
        self.assertEqual((self.root / copy["id"] / "playback.wav").read_bytes(), AUDIO)

    def test_invalid_times_never_overwrite_a_saved_file(self):
        p = self.ready()
        for start, end in [(-1, 0.4), (0.34, 0.8), (0.7, 0.7), (0.9, 0.8),
                           (0.4, 1.1), (float("nan"), 0.8), (0.4, float("inf"))]:
            with self.subTest(start=start, end=end):
                bad = [WORDS[0], dict(WORDS[1], start=start, end=end)]
                with self.assertRaises(ValueError):
                    self.lib.change(p["id"], dict(revision=p["revision"], transcript="Bad", words=bad))
                self.assertEqual(self.lib.read(p["id"]), p)

    def test_partial_upload_or_corrupt_archive_leaves_no_project(self):
        with self.assertRaises(ValueError):
            self.lib.upload(INFO, io.BytesIO(AUDIO), len(AUDIO) + 1)
        with self.assertRaises(ValueError):
            self.lib.upload({"ext": "cadence"}, io.BytesIO(b"invalid"), 7)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.lib.listing(), [])

    def test_batch_names_and_portable_project_round_trip(self):
        projects = [self.ready(name) for name in ("Café", "CAFÉ", "A/B", "CON")]
        out = io.BytesIO()
        self.assertEqual(export_file(out, self.root, projects, "cadence", False), "Cadence exports.zip")
        with ZipFile(out) as batch:
            self.assertTrue(all(entry.date_time == (1980, 1, 1, 0, 0, 0) for entry in batch.infolist()))
            self.assertEqual(batch.namelist(), [
                "Café.cadence", "CAFÉ (2).cadence", "A_B.cadence", "_CON.cadence",
            ])
            for filename, original in zip(batch.namelist(), projects):
                data = batch.read(filename)
                restored = self.lib.upload({"ext": "cadence"}, io.BytesIO(data), len(data))
                self.assertNotEqual(restored["id"], original["id"])
                for field in ("name", "language", "words", "transcript", "duration", "status"):
                    self.assertEqual(restored[field], original[field])
                for audio in ("audio.wav", "playback.wav"):
                    self.assertEqual((self.root / restored["id"] / audio).read_bytes(), AUDIO)

    def test_project_exports_leave_machine_and_library_details_behind(self):
        first, second = self.ready(), self.ready()
        first.update(error=str(self.root / "private.log"), draft={"transcript": "unused draft"})
        results = []
        for project in (first, second):
            out = io.BytesIO()
            export_file(out, self.root, [project], "cadence", False)
            results.append(out.getvalue())
            with ZipFile(out) as archive:
                data = json.loads(archive.read("project.json"))
                self.assertEqual(set(data), {"name", "language", "duration", "transcript",
                                              "words", "unaligned", "warning", "source"})
                self.assertEqual(data["words"], WORDS)
                self.assertEqual(archive.read("audio.wav"), AUDIO)
                for entry in archive.infolist():
                    self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                    self.assertEqual(entry.create_system, 0)
                    self.assertFalse(entry.comment or entry.extra)
        self.assertEqual(results[0], results[1])

    def test_exports_use_saved_times_and_unicode(self):
        p = self.ready()
        self.assertEqual(json.loads(encode(p, "json", False))["words"], WORDS)
        self.assertEqual(encode(p, "txt", False).decode(), "Très bien.")
        rows = csv.reader(io.StringIO(encode(p, "csv", False).decode("utf-8-sig")))
        self.assertEqual(list(rows)[1:], [["Très", "0.100", "0.350"], ["bien.", "0.400", "0.875"]])
        self.assertEqual(encode(p, "srt", False).decode(),
                         "1\n00:00:00,100 --> 00:00:00,350\nTrès\n\n"
                         "2\n00:00:00,400 --> 00:00:00,875\nbien.\n\n")
        self.assertEqual(encode(p, "vtt", True).decode(),
                         "WEBVTT\n\n00:00:00.100 --> 00:00:00.875\nTrès bien.\n\n")

    def run_pending(self):
        # Stop the otherwise permanent worker when the temporary queue drains.
        get = self.lib.jobs.get

        def next_job(timeout=None):
            if self.lib.jobs.empty():
                raise StopIteration
            return get(block=False)

        with patch.object(self.lib.jobs, "get", next_job), self.assertRaises(StopIteration):
            self.lib.worker()

    def test_interruption_progress_failure_retry_and_cancel(self):
        p = self.lib.upload(INFO, io.BytesIO(AUDIO), len(AUDIO))
        self.lib = Library(self.root, seed=False, start=False)
        observed = []

        def fail(report):
            report("Checking local model")
            observed.extend(self.lib.listing())
            raise RuntimeError("Out of disk space")

        with patch("runtime_setup.model_python", side_effect=fail):
            self.run_pending()
        self.assertEqual(observed[0]["status"], "aligning")
        self.assertEqual(observed[0]["progress"], "Checking local model")
        failed = self.lib.read(p["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertIn("Out of disk space", failed["error"])
        self.assertEqual(self.lib.listing()[0]["progress"], "")
        retry = self.lib.change(p["id"], dict(INFO, revision=failed["revision"], action="align"))
        canceled = self.lib.change(p["id"], dict(revision=retry["revision"], action="cancel"))
        with patch.object(self.lib, "run_job") as run:
            self.run_pending()
            run.assert_not_called()
        self.assertEqual(self.lib.read(p["id"]), canceled)

    def test_cancel_realign_preserves_original_transcript_and_times(self):
        p = self.ready()
        job = self.lib.change(p["id"], dict(revision=p["revision"], action="align",
                                            language="en", transcript="Very good."))
        with self.assertRaises(Conflict):
            self.lib.change(p["id"], dict(revision=job["revision"], name="Busy"))
        restored = self.lib.change(p["id"], dict(revision=job["revision"], action="cancel"))
        for field in ("transcript", "language", "words", "status"):
            self.assertEqual(restored[field], p[field])

    def test_batch_worker_uses_one_process_and_commits_only_successful_results(self):
        # Stand-in for aligner.py's line protocol. Exercise the real process and file handoff.
        (self.root / "aligner.py").write_text(
            """import json, shutil, sys
from pathlib import Path

for line in sys.stdin:
    source, language, text, output = json.loads(line)
    if language != "fr":
        print("ERROR Unsupported test language")
        continue
    word = Path(text).read_text(encoding="utf8")
    shutil.copyfile(source, Path(output).with_name("playback.wav"))
    result = dict(duration=1, words=[dict(text=word, start=0.1, end=0.9)], unaligned=[], warning="")
    Path(output).write_text(json.dumps(result), encoding="utf8")
    print("DONE")
""", encoding="utf8")
        projects = [self.lib.upload(dict(INFO, transcript=t), io.BytesIO(AUDIO), len(AUDIO))
                    for t in ("Été", "Hiver")]
        self.addCleanup(self.lib.stop_engine)
        with (patch("runtime_setup.model_python", return_value=sys.executable),
              patch("library.ROOT", self.root), patch("library.subprocess.Popen", wraps=Popen) as spawn):
            self.run_pending()
            self.assertEqual(spawn.call_count, 1)
            for p in projects:
                ready = self.lib.read(p["id"])
                self.assertEqual(ready["status"], "ready", ready["error"])
                self.assertEqual(ready["words"], [dict(text=p["transcript"], start=0.1, end=0.9)])
                self.assertEqual((self.root / p["id"] / "playback.wav").read_bytes(), AUDIO)
            self.lib.change(ready["id"], dict(revision=ready["revision"], action="align",
                                              language="en", transcript="Winter"))
            self.run_pending()
            failed = self.lib.read(ready["id"])
            self.assertIn("Unsupported test language", failed["error"])
            self.assertEqual(failed["words"], ready["words"])
            self.assertEqual(failed["transcript"], ready["transcript"])


class ServerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.start_server()
        self.addCleanup(self.stop_server)

    def start_server(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.library = Library(self.root, start=False)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()

    def stop_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request(self, path, body=None, status=200, *, interrupt=False, **headers):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            if isinstance(body, dict):
                body = json.dumps(body).encode()
            if body is not None:
                headers.setdefault("X-Cadence", "1")
            if interrupt:
                headers["Content-Length"] = str(len(body))
                body = body[:len(body) // 2]
            conn.request("GET" if body is None else "POST", path, body, headers)
            if interrupt:
                conn.sock.shutdown(socket.SHUT_WR)
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, data[:200])
            if data and response.headers.get_content_type() == "application/json":
                data = json.loads(data)
            return data, response.headers
        finally:
            conn.close()

    def open_backup(self, key, body, status=201, **options):
        response, _ = self.request("/api/imports/" + key, body, status, **options,
                                   **{"Content-Type": "application/octet-stream"})
        if status == 201:
            self.assertEqual(response, {"id": key})
            return self.request("/api/projects/" + key)[0]
        self.assertTrue(response["error"])

    def test_cadence_save_open_and_restart_preserve_edits(self):
        sample = self.request("/api/projects")[0][0]
        original = "/api/projects/" + sample["id"]
        audio, _ = self.request(original + "/audio")
        changes = dict(name="Révision 2", transcript="Très\nbien !",
                       words=[dict(WORDS[0], start=0.123), dict(WORDS[1], text="bien !", end=0.901)])
        saved, _ = self.request(original, dict(changes, revision=sample["revision"]))
        export = dict(ids=[saved["id"]], format="cadence")
        self.request("/api/export", dict(export, revision=sample["revision"]), 409)
        data, headers = self.request("/api/export", dict(export, revision=saved["revision"]))
        self.assertTrue(headers["Content-Disposition"].endswith(".cadence"))
        self.request(original, dict(action="delete", revision=saved["revision"]))

        key = "a" * 32
        restored = self.open_backup(key, data)
        self.assertFalse(restored["sample"])
        for field, value in changes.items():
            self.assertEqual(restored[field], value)
        for field in ("language", "duration", "status"):
            self.assertEqual(restored[field], saved[field])
        path = "/api/projects/" + key
        self.stop_server()
        self.start_server()
        self.assertEqual(self.request(path)[0], restored)
        self.assertEqual(self.request(path + "/audio")[0], audio)
        self.assertTrue(self.server.library.jobs.empty())
        edited, _ = self.request(path, dict(revision=restored["revision"], name="Encore"))
        self.assertEqual(edited["name"], "Encore")

    def test_retry_after_lost_response_leaves_saved_changes_untouched(self):
        key = "b" * 32
        data = backup()
        p = self.open_backup(key, data)
        path = "/api/projects/" + key
        edited, _ = self.request(path, dict(revision=p["revision"], name="Second take"))
        before = self.request("/api/projects")[0]
        self.open_backup(key, data, 409)
        self.assertEqual(self.request("/api/projects")[0], before)
        self.assertEqual(self.request(path)[0], edited)
        self.assertEqual(self.request(path + "/audio")[0], AUDIO)

    def test_interrupted_or_invalid_backup_leaves_import_id_reusable(self):
        key = "c" * 32
        before = self.request("/api/projects")[0]
        data = backup()
        self.open_backup(key, data, 400, interrupt=True)
        for label, bad in [
            ("truncated ZIP", data[:-20]),
            ("bad metadata CRC", backup(damaged=["project.json"])),
            ("both copies damaged", backup(damaged=["audio.wav", "playback.wav"])),
            ("out-of-range edit", backup(words=[dict(WORDS[0], end=1.5)])),
        ]:
            with self.subTest(label=label):
                self.open_backup(key, bad, 400)
                self.assertFalse((self.root / key).exists())
                self.assertEqual(self.request("/api/projects")[0], before)
        self.assertEqual(self.open_backup(key, data)["words"], WORDS)

    def test_cadence_recovers_from_either_recording_copy(self):
        for index, name in enumerate(("audio.wav", "playback.wav")):
            for offset, failure in enumerate(("missing", "damaged")):
                with self.subTest(name=name, failure=failure):
                    key = f"{index * 2 + offset:032x}"
                    p = self.open_backup(key, backup(**{failure: [name]}))
                    self.assertEqual(p["source"], "playback.wav" if name == "audio.wav" else "audio.wav")
                    self.assertEqual(p["status"], "ready")
                    self.assertEqual(p["words"], WORDS)
                    self.assertEqual(self.request("/api/projects/" + key + "/audio")[0], AUDIO)
                    data, _ = self.request("/api/export", dict(ids=[key], format="cadence"))
                    with ZipFile(io.BytesIO(data)) as archive:
                        self.assertIsNone(archive.testzip())
                        self.assertEqual(archive.read("playback.wav"), AUDIO)
        self.assertTrue(self.server.library.jobs.empty())

    def test_import_edit_and_export(self):
        self.assertEqual(self.request("/api/ping")[0], "Cadence")
        info = json.dumps(INFO, ensure_ascii=False).encode()
        p, _ = self.request("/api/projects", info + AUDIO, 201, **{"X-Metadata-Length": str(len(info))})
        path = "/api/projects/" + p["id"]
        self.assertEqual(self.request(path)[0], p)
        canceled, _ = self.request(path, dict(action="cancel", revision=p["revision"]))
        self.request(path, dict(action="delete", revision=p["revision"]), 409)
        body, headers = self.request("/api/export", dict(ids=[p["id"]], format="txt"))
        self.assertEqual(body.decode(), INFO["transcript"])
        self.assertIn("Caf%C3%A9.txt", headers["Content-Disposition"])
        self.request("/api/export", dict(ids=[p["id"]], format="srt"), 400)
        self.request(path, dict(action="delete", revision=canceled["revision"]))
        self.request(path, status=404)

    def test_sample_audio_and_seeking(self):
        rows, _ = self.request("/api/projects")
        self.assertTrue(rows[0]["sample"])
        path = "/api/projects/" + rows[0]["id"] + "/audio"
        audio, headers = self.request(path)
        self.assertEqual(headers["Content-Type"], "audio/wav")
        self.assertTrue(audio.startswith(b"RIFF"))
        block, headers = self.request(path, status=206, Range="bytes=5-25")
        self.assertEqual(block, audio[5:26])
        self.assertEqual(headers["Content-Range"], f"bytes 5-25/{len(audio)}")
        self.assertEqual(self.request(path, status=206, Range="bytes=-8")[0], audio[-8:])
        self.request(path, status=416, Range=f"bytes={len(audio)}-")

    def test_browser_requires_local_origin_and_edit_header(self):
        self.request("/api/projects", status=403, Origin="https://example.org")
        self.request("/api/projects", {}, 403, **{"X-Cadence": ""})


if __name__ == "__main__":
    unittest.main()
