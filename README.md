# Cadence

Bring your audio and transcripts into perfect sync.

Cadence uses Cohere Transcribe 2.0 Nano on your computer to match each word to its recording. Drag word boundaries in the browser, adjust several words at once, then save a portable `.cadence` project or export captions and timestamps.

## Start locally

Download the project with **Code → Download ZIP**. Extract the whole ZIP into a new folder. Close any earlier copy of Cadence before starting.

- **Mac** — Double-click **Open Cadence.html** and choose **Copy command**. Press Command + Space, type Terminal and press Return. Paste with Command + V and press Return again.
- **Windows** — Double-click **Start Cadence.bat**.
- **Linux** — Open **Open Cadence.html** and paste its command into a terminal.

Keep the terminal open while you work. If the browser tab closes, reopen [Cadence on this computer](http://127.0.0.1:8765/). The editor opens in your browser. See [Start here](Start%20here.txt) for recording, timing and export instructions.

To update, use the same computer and user account. Choose **Library** to find your work. If an earlier alignment failed, choose **Review transcript** and **Align words**. You can also import a saved `.cadence` file with **Open project**.

## Align a recording

1. Choose **Import files** and add a recording and transcript. For a batch, match the names, such as `Scene 1.wav` with `Scene 1.txt` and `Scene 2.wav` with `Scene 2.txt`.
2. Select the language and choose **Align audio**. Allow at least 4 GB of free space and internet access the first time.
3. Click a word and drag its handles to adjust the timing. Press Space to play.
4. Choose **Save project** for a copy you can reopen later with **Open project**.

## How it works

Cadence runs a local Python server on `127.0.0.1` and uses your browser for editing. The editor uses no npm packages at runtime. The recordings, transcripts and projects stay on the computer. There is no telemetry in the frontend. An initial installation may download uv and Python from GitHub, packages from PyPI and the PyTorch CPU index, and [Cohere Transcribe 2.0 Nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano) from Hugging Face. Allow at least 4 GB free before installing, plus space for your files. Subsequent alignment uses the local cache.

Cadence decodes audio with PyAV, averages channels, resamples to 16 kHz using soxr in very high quality mode and runs Cohere's encoder in float32. It uses both the CTC and 10 ms word boundary heads against the supplied text. The 10 ms figure is the model's resolution. Real boundaries can differ. Longer recordings use the model's quiet-point splitting with a single full-transcript alignment pass. Jobs run one at a time, with one model load for consecutive files. The worker exits after 5 idle seconds on Windows and 45 on other systems.

On Windows, Cadence reads one encoder layer at a time from the pinned checkpoint. It uses both timing heads and the first 19 encoder layers at float32 precision. This lowers peak memory use and can increase disk reads. Set `CADENCE_LOW_MEMORY=1` to test the same path on another system or `CADENCE_LOW_MEMORY=0` to use the full model. Cadence never changes Windows paging settings. If error 1455 persists after closing other programs, consult IT about the [Windows paging file](https://learn.microsoft.com/en-us/troubleshoot/windows-client/performance/introduction-to-the-page-file).

Use a transcript that follows the speech closely. Chinese and Japanese use token boundaries. The editor reports words the model leaves untimed and keeps the original transcript. Review any warning before exporting. CSV and subtitles contain timed words only. JSON includes the complete transcript, warnings and untimed words. Use JSON when you need exact text, as CSV escapes spreadsheet formula prefixes.

## Files and recovery

- Import WAV, MP3, M4A, FLAC, OGG, AAC, Opus, AIFF, WebM, MP4 or WMA, up to 2 GB per file. Available memory and disk space limit practical recording length. Import plain text, SRT or WebVTT, or paste the transcript. Existing caption timestamps are discarded during alignment.
- Use the title menu for rename, duplicate, realign or delete. Use Edit text to add or remove words and align again. A failed realignment preserves previous timings. Retry from Review transcript. Undo and redo cover timing and word edits in the current open session.
- Each project lives under `~/.cadence/projects` with its original audio, a mono playback WAV and an atomically replaced JSON record. Delete removes only the project's local copies. An interrupted alignment restarts the next time you launch.
- Cadence saves every edit locally. **Library** lists the most recently saved projects first. The editor remembers the last open project in this browser.
- **Save project** (⌘/Ctrl+S) saves a self-contained `.cadence` copy with the audio, transcript and current word timings. Later edits save to Library. Click **Save project** again to write an updated copy.
- **Open project** (⌘/Ctrl+O) or drag a `.cadence` file into the editor to open an independent copy. Saved timings load without running alignment. If one audio copy is damaged, Cadence tries to recover from the other. Rebuilding missing playback audio may require a one-time audio decoder download.
- Use the arrow beside **Save project** for other formats. To save several projects, select them in **Library** and choose **Export**. Extract the ZIP before opening the individual `.cadence` files. These files include the recording. Cadence does not encrypt Library storage or exports.
- `~/.cadence/runtime` holds the isolated model environment and `~/.cadence/models` holds the model cache. Keep the projects folder if removing downloaded software. To change storage, set `CADENCE_HOME` before launching. An existing `HF_HOME` overrides the default model cache.
- If an install fails, check internet access and available space. Retry from the project. For an existing Python environment with the exact model dependencies, set `CADENCE_PYTHON` to that interpreter. Apple silicon macOS 14+, Windows x64 and Linux glibc 2.28+ x64 or arm64 are the automatic installation targets.

## Development

Use Python 3.9+ for the server. Run `python3 server.py --open` in this directory. The launchers can provision Python if required. The model worker uses Python 3.12 and the versions in [model-requirements.txt](model-requirements.txt). To avoid concurrent edits, run one server per library.

Run the offline unit tests from the source directory.

```sh
python3 -m unittest discover -s tests -v
node --test tests/timing.test.mjs
```

After the first alignment, run the model integration test on macOS or Linux.

```sh
CADENCE_TEST_MODEL=1 HF_HUB_OFFLINE=1 ~/.cadence/runtime/aligner/bin/python -m unittest discover -s tests -p test_aligner.py
```

Run `python3 package_app.py` to rebuild `dist/Cadence-Local.zip`. The build uses an explicit list of files and excludes local projects, caches and model weights.

## Credits

[Clash Grotesk](https://www.fontshare.com/fonts/clash-grotesk) is from Indian Type Foundry and is bundled with its [license](web/ClashGrotesk-LICENSE.txt). Icons are from [Lucide](web/Lucide-LICENSE.txt). The example uses [LibriVox narration](example/SOURCE.md). The [Cohere checkpoint](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano/tree/d99838e261282b5198596c33d7a106ca66230ff0) is downloaded separately.
