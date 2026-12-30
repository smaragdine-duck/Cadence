"""Worker tests. Set CADENCE_TEST_MODEL=1 in the installed runtime for offline inference."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import aligner


class AlignmentTests(unittest.TestCase):
    def test_native_errors_keep_the_underlying_windows_diagnosis(self):
        wrapped = RuntimeError("Could not start")
        wrapped.__cause__ = OSError("[WinError 126] c10.dll or one of its dependencies")
        self.assertIn("Visual C++", aligner.message(wrapped))
        self.assertIn("1114", aligner.message(OSError("[WinError 1114] c10.dll")))
        for error in ("Windows reported OS error 1455", "[WinError 1455] Cannot load c10.dll",
                      "0xc000012d", "The paging file is too small for this operation to complete."):
            self.assertIn("virtual memory", aligner.message(RuntimeError(error)))
        self.assertEqual(aligner.message(ValueError("line 126 in the transcript")), "line 126 in the transcript")

    def test_windows_defaults_to_streaming(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(aligner.sys, "platform", "win32"):
            self.assertTrue(aligner.low_memory())
            os.environ["CADENCE_LOW_MEMORY"] = "0"
            self.assertFalse(aligner.low_memory())

    def test_preserve_spelling_silence_and_incomplete_alignment(self):
        result = aligner.result_for_editor({
            "chunks": [
                {"text": "Écoutez,", "timestamp": (0.29, 0.73)},
                {"text": "Écoutez!", "timestamp": (1.21, 1.6)},
            ],
            "unaligned_words": [{"text": "encore", "index": 2}],
            "alignment_error": "The last word could not be aligned.",
        }, 1.6)
        self.assertEqual(result["words"], [
            {"text": "Écoutez,", "start": 0.29, "end": 0.73},
            {"text": "Écoutez!", "start": 1.21, "end": 1.6},
        ])
        self.assertEqual(result["unaligned"], ["encore"])
        self.assertIn("last word", result["warning"])

    def test_bad_or_empty_model_output_is_never_estimated(self):
        with self.assertRaisesRegex(ValueError, "No words"):
            aligner.result_for_editor({"chunks": []}, 2.0)
        for timestamp in [(-1, 1), (0.02, 0.11), (1, 1), (1, 2.01),
                          (float("nan"), 1), (0.7, float("inf"))]:
            with self.subTest(timestamp=timestamp), self.assertRaises(ValueError):
                aligner.result_for_editor({"chunks": [
                    {"text": "one", "timestamp": (0.0, 0.5)},
                    {"text": "two", "timestamp": timestamp},
                ]}, 2.0)

    def test_batch_protocol(self):
        paths = ["audio.wav", "auto", "résumé.txt", "result.json"]
        jobs = io.StringIO((json.dumps(paths) + "\n") * 2)
        output = io.StringIO()
        with patch("sys.stdin", jobs), patch("sys.stdout", output), \
                patch.object(aligner, "run", side_effect=[ValueError("bad\ninput"), None]) as run:
            aligner.serve()
        self.assertEqual(output.getvalue().splitlines(), ["ERROR bad input", "DONE"])
        run.assert_called_with(Path(paths[0]), paths[1], Path(paths[2]), Path(paths[3]))


@unittest.skipUnless(os.environ.get("CADENCE_TEST_MODEL") == "1", "Requires a cached Cohere Nano model")
class RealModelTests(unittest.TestCase):
    def test_sample_long_and_short(self):
        os.environ.setdefault("HF_HOME", str(Path.home() / ".cadence" / "models"))
        os.environ["HF_HUB_OFFLINE"] = "1"
        sample = Path(aligner.__file__).parent / "example"
        info = json.loads((sample / "sample.json").read_text(encoding="utf8"))
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "words.txt"
            result = Path(tmp) / "result.json"
            transcript.write_text(info["transcript"], encoding="utf8")
            aligner.run(sample / "sample.wav", "en", transcript, result)
            aligned = json.loads(result.read_text(encoding="utf8"))
            self.assertEqual(aligned["unaligned"], [])
            self.assertFalse(aligned["warning"])
            self.assertEqual([w["text"] for w in aligned["words"]], info["transcript"].split())
            if aligner.low_memory():
                model = aligner.load_model()[1]
                self.assertTrue(all(p.device.type == "meta" for p in model.model.encoder.layers.parameters()))
                self.assertIsNone(model.model.decoder)
                self.assertEqual(len(model.model.encoder.layers), 19)
            self.assertGreater(aligned["duration"], 35)
            self.assertGreater(aligned["words"][-1]["end"], 35)
            self.assertAlmostEqual(aligned["words"][0]["start"], 0.24, delta=0.05)
            with wave.open(str(Path(tmp) / "playback.wav")) as playback:
                self.assertEqual(playback.getparams()[:3], (1, 2, 16000))
                self.assertEqual(playback.getnframes(), round(16000 * aligned["duration"]))
            clip = Path(tmp) / "short.wav"
            with wave.open(str(sample / "sample.wav")) as source, wave.open(str(clip), "wb") as out:
                out.setparams(source.getparams())
                out.writeframes(source.readframes(6 * 16000))
            sentence = info["transcript"].split(" Once")[0]
            transcript.write_text(sentence, encoding="utf8")
            aligner.run(clip, "auto", transcript, result)
            aligned = json.loads(result.read_text(encoding="utf8"))
            self.assertEqual([w["text"] for w in aligned["words"]], sentence.split())
            self.assertFalse(aligned["warning"])
            self.assertEqual(aligner.load_model.cache_info().currsize, 1)


if __name__ == "__main__":
    unittest.main()
