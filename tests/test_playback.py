"""Offline checks for opening recordings without aligning a transcript."""

import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import wave

import playback
import runtime_setup


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="Cadence audio ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.source = self.home / "résumé 1.wav"
        self.output = self.home / "playback.wav"
        self.sample = (runtime_setup.APP / "example" / "sample.wav").read_bytes()

    def test_pcm_copy_strips_extra_chunks_without_a_runtime(self):
        data = self.sample
        metadata = b"JUNK" + struct.pack("<I", 3) + b"abc\0"
        self.source.write_bytes(data[:4] + struct.pack("<I", len(data) - 8 + len(metadata))
                                + data[8:36] + metadata + data[36:])
        with patch.object(playback, "_decoder_python", side_effect=AssertionError):
            playback.prepare_playback(self.source, self.output)
        self.assertEqual(self.output.read_bytes(), data)

    def test_truncated_audio_preserves_previous_playback(self):
        self.source.write_bytes(self.sample[:-20])
        self.output.write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            playback.prepare_playback(self.source, self.output)
        self.assertEqual(self.output.read_bytes(), b"previous")
        self.assertEqual(set(self.home.iterdir()), {self.source, self.output})

    def test_oversized_metadata_chunk_has_an_explanation(self):
        self.source.write_bytes(b"RIFF" + struct.pack("<I", 16) + b"WAVEJUNK" + struct.pack("<I", 12345))
        with self.assertRaisesRegex(ValueError, "WAV"):
            playback.prepare_playback(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_first_install_is_decoder_only_and_reusable(self):
        runtime = self.home / "runtime"
        interpreter = "Scripts/python.exe" if runtime_setup.WINDOWS else "bin/python"
        python = runtime / "playback" / interpreter
        status = []

        def install(args, env):
            if args[1] == "venv":
                python.parent.mkdir(parents=True)
                python.touch()

        with patch.dict(os.environ, CADENCE_HOME=str(self.home), CADENCE_PYTHON=""), \
                patch.object(runtime_setup, "_run", side_effect=install) as run:
            self.assertEqual(playback._decoder_python(status.append), python)
            self.assertEqual(run.call_count, 3)
            args = run.call_args.args[0]
            packages = args[args.index(python) + 1:]
            self.assertEqual({arg.split("==")[0] for arg in packages}, {"av", "numpy", "soxr"})
            self.assertEqual(playback._decoder_python(status.append), python)
            installed = runtime / "aligner"
            (installed / interpreter).parent.mkdir(parents=True)
            (installed / interpreter).touch()
            (installed / ".cadence-installed").touch()
            self.assertEqual(playback._decoder_python(status.append), installed / interpreter)
            self.assertEqual(run.call_count, 3)

    def test_stereo_conversion_using_installed_runtime(self):
        home = Path(os.environ.get("CADENCE_HOME") or "~/.cadence").expanduser()
        if not os.environ.get("CADENCE_PYTHON") and not (home / "runtime/aligner/.cadence-installed").is_file():
            self.skipTest("Requires an installed decoder")
        with wave.open(str(self.source), "wb") as out:
            out.setparams((2, 2, 44100, 44100, "NONE", "not compressed"))
            out.writeframes(struct.pack("<hh", 4000, 8000) * 44100)
        with patch.object(runtime_setup, "_run", side_effect=AssertionError):
            playback.prepare_playback(self.source, self.output)
        self.assertEqual(self.output.stat().st_size, 44 + 16000 * 2)
        with wave.open(str(self.output), "rb") as audio:
            self.assertEqual(audio.getparams()[:4], (1, 2, 16000, 16000))
            audio.setpos(8000)
            self.assertAlmostEqual(struct.unpack("<h", audio.readframes(1))[0], 6000, delta=1)
