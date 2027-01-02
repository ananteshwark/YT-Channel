"""Standalone Chatterbox Turbo runner. Run with the dedicated CUDA Python."""
import argparse
import hashlib
import json
import random
import re
import time
from pathlib import Path


def chunks(text, limit=48):
    """Group sentences within the speech model's window without dropping words."""
    block = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        words = sentence.split()
        if block and len(block) + len(words) > limit:
            yield " ".join(block)
            block = []
        while len(words) > limit:
            yield " ".join(words[:limit])
            words = words[limit:]
        block.extend(words)
    if block:
        yield " ".join(block)


def run(script, folder, model_dir, seed, redo):
    import numpy as np
    import soundfile as sf
    import torch
    from chatterbox.tts_turbo import ChatterboxTurboTTS

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA required for Chatterbox. Check the installed torch build.")
    print("GPU:", torch.cuda.get_device_name(0), "CUDA:", torch.version.cuda, flush=True)
    torch.set_float32_matmul_precision("high")
    model = ChatterboxTurboTTS.from_local(model_dir, device="cuda")
    if not (next(model.t3.parameters()).is_cuda and next(model.s3gen.parameters()).is_cuda):
        raise RuntimeError("Speech models did not load on CUDA")
    sr = model.sr
    folder.mkdir(parents=True, exist_ok=True)
    scenes = json.loads(script.read_text(encoding="utf8"))["scenes"]
    manifest = []
    timeline = [np.zeros(int(sr * 0.18), dtype=np.float32)]
    cursor = len(timeline[0])
    start = time.monotonic()
    for i, scene in enumerate(scenes, 1):
        text = scene["narration"].strip()
        if not text:
            raise ValueError(f"Scene {i} has no narration")
        key = hashlib.sha256(f"{seed}:{text}".encode()).hexdigest()[:16]
        path = folder / f"{i:03}-{key}.wav"
        if i in redo or not path.exists():
            take = seed + 101 * i + redo.get(i, 0)
            random.seed(take)
            np.random.seed(take)
            torch.manual_seed(take)
            pieces = []
            with torch.inference_mode():
                for part in chunks(text):
                    if pieces:
                        pieces.append(np.zeros(int(sr * 0.16), dtype=np.float32))
                    wave = model.generate(part, temperature=0.68, top_p=0.93).flatten().numpy()
                    if not np.isfinite(wave).all() or len(wave) < sr * 0.2 or np.max(np.abs(wave)) < 0.01:
                        raise ValueError(f"Invalid speech in scene {i}")
                    fade = int(sr * 0.01)
                    wave[:fade] *= np.linspace(0, 1, fade)
                    wave[-fade:] *= np.linspace(1, 0, fade)
                    pieces.append(wave)
            tmp = path.with_suffix(".tmp.wav")
            sf.write(tmp, np.concatenate(pieces), sr, subtype="FLOAT")
            tmp.replace(path)
        wave, rate = sf.read(path, dtype="float32")
        if rate != sr:
            raise ValueError("Cached scene sample rate mismatch")
        gap = 0.48 if scene["section"] in ("promise", "pattern_interrupt", "payoff") else 0.32
        manifest.append({"scene": i, "id": scene["id"], "start": cursor / sr,
                         "end": (cursor + len(wave)) / sr, "text": text})
        timeline.extend([wave, np.zeros(int(sr * gap), dtype=np.float32)])
        cursor += len(wave) + len(timeline[-1])
        print(f"Scene {i}/{len(scenes)}: {len(wave)/sr:.2f}s, elapsed {time.monotonic()-start:.1f}s", flush=True)
    sf.write(folder / "raw.wav", np.concatenate(timeline), sr, subtype="FLOAT")
    (folder / "scenes.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    print(f"Completed {cursor/sr:.1f}s. Peak CUDA memory {torch.cuda.max_memory_allocated()/1e9:.2f} GB.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("script", type=Path)
    ap.add_argument("folder", type=Path)
    ap.add_argument("model_dir", type=Path)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--redo", type=int, nargs="*", default=[])
    ap.add_argument("--take", type=int, default=1)
    args = ap.parse_args()
    run(args.script, args.folder, args.model_dir, args.seed, dict.fromkeys(args.redo, args.take))
