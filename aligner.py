"""Local Cohere Transcribe 2 Nano worker. All model imports stay in this process."""

import argparse
from functools import cache
import json
import math
import os
from pathlib import Path
import re
import sys
import wave


MODEL = "CohereLabs/cohere-transcribe-2.0-nano"
REVISION = "d99838e261282b5198596c33d7a106ca66230ff0"
MODEL_FILES = (
    "config.json", "processor_config.json", "generation_config.json",
    "chat_template.jinja", "special_tokens_map.json", "tokenizer.json",
    "tokenizer_config.json", "alignment_tokenizer/tokenizer.json",
    "alignment_tokenizer/tokenizer_config.json", "model.safetensors",
)
LANGUAGES = "auto ar de el en es fr it ja ko nl pl pt vi zh".split()
RATE = 16_000


def progress(message):
    print(message, flush=True)


def checkpoint():
    """Fetch just the pinned inference files once. Subsequent runs make no requests."""
    from huggingface_hub import hf_hub_download, try_to_load_from_cache

    downloading = False
    for name in MODEL_FILES:
        filename = try_to_load_from_cache(MODEL, name, revision=REVISION)
        if not isinstance(filename, str):
            if not downloading:
                progress("Downloading Cohere Nano…")
                downloading = True
            try:
                filename = hf_hub_download(MODEL, name, revision=REVISION, token=False)
            except Exception as exc:
                raise RuntimeError(
                    "Could not download Cohere Nano. Check your internet connection "
                    "and free disk space, then try again."
                ) from exc
    # model.safetensors is the last file, in the snapshot's root directory.
    return Path(filename).parent


def decode_audio(path):
    """Decode locally, average channels, and resample once without trimming pauses."""
    import av
    import numpy as np
    import soxr

    samples = bytearray()
    try:
        # An already-open stream also lets us forbid URLs and external media references.
        with path.open("rb") as source, av.open(source, options={"protocol_whitelist": "pipe"}) as container:
            if not container.streams.audio:
                raise ValueError("Missing audio stream")
            stream = container.streams.audio[0]
            planar = av.AudioResampler(format="fltp")
            resampler = None
            for frame in container.decode(stream):
                for floats in planar.resample(frame):
                    if resampler is None:
                        resampler = soxr.ResampleStream(floats.sample_rate, RATE, 1, quality="VHQ")
                    mono = floats.to_ndarray().mean(axis=0, dtype=np.float32)
                    samples.extend(resampler.resample_chunk(mono).tobytes())
            if resampler is not None:
                samples.extend(resampler.resample_chunk(np.empty(0, dtype=np.float32), last=True).tobytes())
    except (OSError, ValueError, EOFError, av.error.FFmpegError) as exc:
        raise ValueError("Could not read this recording. Try exporting it as a WAV file.") from exc

    audio = np.frombuffer(samples, dtype=np.float32)
    if len(audio) < RATE // 20:
        raise ValueError("The recording is too short. Choose a file with audible speech.")
    if not np.isfinite(audio).all() or not np.any(audio):
        raise ValueError("The recording is silent or damaged. Check the audio file.")
    return audio


def write_playback(path, audio):
    """The editor plays the same samples in the same timebase as the aligner."""
    import numpy as np

    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, len(audio), "NONE", "not compressed"))
        for i in range(0, len(audio), RATE * 30):
            pcm = np.rint(audio[i:i + RATE * 30] * 32768).clip(-32768, 32767)
            out.writeframesraw(pcm.astype("<i2").tobytes())


def encode(model, inputs):
    features = inputs["input_features"].to(device=model.device, dtype=model.dtype)
    mask = inputs["attention_mask"].to(device=model.device)
    head = model.config.alignment_head_config
    layers = [head.word_timestamp_layer + 1, head.word_boundary_layer + 1]
    encoded = model.model.encoder(features, attention_mask=mask, output_hidden_states=layers)
    # Both the 80 ms CTC head and the 10 ms boundary head. No ASR decoding.
    return model.get_alignment_logits(encoded, features, mask)


class ChunkLogits:
    """Supply rows on demand to the pinned processor's sliding-window aligner.

    Transformers 5.27 reads logits as [chunk, :valid_frames]. Each chunk produces
    ~25 MB of CTC logits. The processor retains its own active window, so we can
    discard each CTC row immediately and keep just two boundary scores per frame.
    The entire transcript still goes through a single alignment pass.
    """

    def __init__(self, chunks, processor, model, language):
        import torch

        self.chunks = chunks
        self.processor = processor
        self.model = model
        self.language = language
        self.pending = set(range(len(chunks)))
        hop = processor.feature_extractor.hop_length
        lengths = torch.tensor([len(c) // hop for c in chunks])
        self.mask = torch.arange(int(lengths.max()))[None, :] < lengths[:, None]
        self.boundaries = torch.zeros((*self.mask.shape, 2))

    @property
    def word_timestamp_logits(self):
        return self

    def __len__(self):
        return len(self.chunks)

    def __getitem__(self, key):
        row, frames = key
        return self._encode_row(row)[frames].cpu()

    def _encode_row(self, row):
        progress(f"Aligning section {row + 1} of {len(self)}")
        inputs = self.processor.apply_transcription_request(self.chunks[row].numpy(), language=self.language)
        logits = encode(self.model, inputs)
        length = int(self.mask[row].sum())
        if int(inputs["attention_mask"].sum()) != length:
            raise RuntimeError("Audio frame count changed during alignment. Try a WAV recording.")
        self.boundaries[row, :length] = logits.word_boundary_logits[0, :length].cpu()
        self.pending.discard(row)
        return logits.word_timestamp_logits[0]

    @property
    def word_boundary_logits(self):
        # When the transcript ends early, the CTC pass can skip trailing chunks.
        # The boundary search still needs the complete recording.
        for row in sorted(self.pending):
            self._encode_row(row)
        return self.boundaries


def align(processor, model, audio, text, language):
    import torch

    extractor = processor.feature_extractor
    with torch.inference_mode():
        if len(audio) <= extractor.max_audio_clip_s * RATE:
            progress("Aligning words")
            inputs = processor.apply_transcription_request(audio, language=language)
            logits = encode(model, inputs)
            mask = inputs["attention_mask"]
            index = inputs["audio_chunk_index"]
        else:
            # Use the model's own 35 s energy-based split points. These land on
            # frame boundaries, avoiding accumulating drift across a recording.
            chunks = extractor._split_audio_chunks_energy(torch.from_numpy(audio))
            logits = ChunkLogits(chunks, processor, model, language)
            mask = logits.mask
            index = [(0, i) for i in range(len(chunks))]
        return processor.align_word_timestamps(
            text, logits, mask, language=language, audio_chunk_index=index
        )


def result_for_editor(alignment, duration):
    words = []
    previous_end = 0.0
    for chunk in alignment["chunks"]:
        start, end = map(float, chunk["timestamp"])
        if not (math.isfinite(end) and previous_end <= start < end <= duration + 1e-6):
            raise ValueError("Cohere returned invalid timestamps. Check the transcript and try again.")
        words.append({"text": chunk["text"], "start": start, "end": end})
        previous_end = end
    if not words:
        raise ValueError("No words could be aligned. Check that the transcript matches the recording.")
    missing = [w["text"] for w in alignment.get("unaligned_words", [])]
    warning = alignment.get("alignment_error") or ""
    if "Infeasible word boundary placement" in warning:
        warning = "Some boundaries could not be refined. Check the word timings."
    return {"duration": duration, "words": words, "unaligned": missing, "warning": warning}


def low_memory():
    return os.getenv("CADENCE_LOW_MEMORY", "1" if sys.platform == "win32" else "0") == "1"


def _layer_key(name):
    """Encoder block renames for the pinned Cohere checkpoint (Transformers 5.27)."""
    name = name.replace("conv.batch_norm.", "conv.norm.")
    for source, target in (("q", "q"), ("k", "k"), ("v", "v"), ("out", "o")):
        name = name.replace(f"self_attn.linear_{source}.", f"self_attn.{target}_proj.")
    return name


def _streaming_model(folder):
    """Keep the timing heads resident. Read one CPU encoder block per forward pass."""
    import torch
    from safetensors import safe_open
    from transformers import AutoConfig, CohereAsrV2ForConditionalGeneration
    from transformers.models.cohere_asr_v2.modeling_cohere_asr_v2 import CohereAsrV2EncoderBlock

    config = AutoConfig.from_pretrained(folder, local_files_only=True, trust_remote_code=False)
    head = config.alignment_head_config
    count = max(head.word_timestamp_layer, head.word_boundary_layer) + 1
    if not 0 < count <= config.encoder_config.num_hidden_layers:
        raise ValueError("Unexpected Cohere timing layer configuration.")
    # pread avoids reserving virtual memory for a writable mapping of the entire
    # checkpoint on Windows. The serial worker owns the reader for its lifetime.
    reader = safe_open(folder / "model.safetensors", framework="pt", device="cpu", backend="pread")
    keys = reader.keys()
    fixed = {k: reader.get_tensor(k) for k in keys
             if not k.startswith(("encoder.layers.", "transf_decoder._decoder.layers."))}
    config.encoder_config.num_hidden_layers = config.decoder_config.num_hidden_layers = 0
    model, info = CohereAsrV2ForConditionalGeneration.from_pretrained(
        None, config=config, state_dict=fixed, local_files_only=True, dtype=torch.float32,
        output_loading_info=True,
    )
    if any(info.values()):
        raise RuntimeError("The cached model does not match this version of Cadence.")
    # Neither language generation nor blocks beyond the last timing head are used.
    del fixed
    model.model.decoder = model.model.multi_modal_projector = model.proj_out = None
    encoder = model.model.encoder
    encoder.config.num_hidden_layers = count

    def unload(block, args, output):
        block.to_empty(device="meta")

    for index in range(count):
        prefix = f"encoder.layers.{index}."
        names = {_layer_key(k[len(prefix):]): k for k in keys if k.startswith(prefix)}
        with torch.device("meta"):
            block = CohereAsrV2EncoderBlock(encoder.config, index)
        if names.keys() != block.state_dict().keys():
            raise RuntimeError("The cached encoder is missing a required alignment weight.")

        def load(module, args, names=names):
            # Same BF16 checkpoint -> FP32 conversion as the full model. No quantization.
            state = {}
            for key, source in names.items():
                value = reader.get_tensor(source)
                state[key] = value.float() if value.is_floating_point() else value
            module.load_state_dict(state, strict=True, assign=True)

        block.register_forward_pre_hook(load)
        block.register_forward_hook(unload, always_call=True)
        encoder.layers.append(block)
    return model.eval()


@cache
def load_model():
    import torch
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    folder = checkpoint()
    progress("Loading Cohere Nano")
    processor = AutoProcessor.from_pretrained(folder, local_files_only=True, trust_remote_code=False)
    if low_memory():
        return processor, _streaming_model(folder)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        folder, local_files_only=True, trust_remote_code=False, use_safetensors=True, dtype=torch.float32
    ).eval()
    if torch.cuda.is_available():
        model.to("cuda")
    return processor, model


def run(audio_path, language, transcript_path, output_path):
    if language not in LANGUAGES:
        raise ValueError("Choose a supported transcript language.")
    text = " ".join(transcript_path.read_text(encoding="utf-8-sig").split())
    if not text:
        raise ValueError("Add a transcript before aligning.")
    if sys.platform == "win32":
        # Load PyTorch's native DLLs before PyAV and before fetching any model files.
        progress("Checking Windows alignment libraries…")
        import torch
        import torchaudio
    progress("Reading audio")
    audio = decode_audio(audio_path)
    processor, model = load_model()
    alignment = align(processor, model, audio, text, None if language == "auto" else language)
    result = result_for_editor(alignment, len(audio) / RATE)
    progress("Saving word timings")
    write_playback(output_path.with_name("playback.wav"), audio)
    output_path.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def windows_issue(error):
    """Handle native exceptions and errors wrapped by the model/file libraries."""
    parts, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        parts.append(str(error))
        if getattr(error, "winerror", None):
            parts.append(f"WinError {error.winerror}")
        error = getattr(error, "__cause__", None) or getattr(error, "__context__", None)
    text = " ".join(parts).lower()
    codes = set(re.findall(r"(?:winerror|os error|windows error)\s*[:=]?\s*(\d+)\b", text))
    if "1455" in codes or "paging file is too small" in text or "0xc000012d" in text:
        return ("Windows ran out of virtual memory (1455). Close other apps and try again. "
                "If it happens again, ask IT about a system-managed paging file and restart after approval. "
                "Your audio and transcript are still in Library.")
    if codes & {"126", "1114"} or "0xc0000135" in text or "0xc0000142" in text:
        code = "1114" if "1114" in codes or "0xc0000142" in text else "126"
        return (f"Windows couldn’t load an alignment library ({code}). Ask IT to install or repair "
                "the latest Microsoft Visual C++ v14 Redistributable (x64), then restart Windows. "
                "If it’s already installed, check available memory and other DLL dependencies.")
    return None


def message(error):
    issue = windows_issue(error)
    if issue:
        return issue
    if isinstance(error, MemoryError) or any(term in str(error).lower() for term in
            ("can't allocate memory", "out of memory", "not enough memory", "bad allocation", "std::bad_alloc")):
        return "Out of memory. Close other programs or use a shorter recording, then retry."
    return " ".join(str(error).split()) or "Alignment failed. Check the audio and transcript."


def serve():
    """Process trusted paths passed by the local queue, one JSON array per line."""
    for line in sys.stdin:
        try:
            audio, language, transcript, output = json.loads(line)
            run(Path(audio), language, Path(transcript), Path(output))
        except Exception as exc:
            progress("ERROR " + message(exc))
        else:
            progress("DONE")


if __name__ == "__main__":
    if low_memory():
        os.environ.update(HF_DEACTIVATE_ASYNC_LOAD="1", OMP_NUM_THREADS="2",
                          MKL_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1")
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    if sys.argv[1:] == ["--serve"]:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
        serve()
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio_path", type=Path)
    parser.add_argument("language", choices=LANGUAGES)
    parser.add_argument("transcript_path", type=Path)
    parser.add_argument("output_path", type=Path)
    try:
        run(**vars(parser.parse_args()))
    except Exception as error:
        sys.exit(message(error))
