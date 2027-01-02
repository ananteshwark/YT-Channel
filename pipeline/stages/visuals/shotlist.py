"""Turn the approved script + voice timing into a shot list."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from pipeline import settings


@dataclass
class Shot:
    index: int
    scene_id: str
    kind: str              # stock | chart | text | screenshot
    seconds: float
    query: str = ""
    text: str = ""
    chart: dict = field(default_factory=dict)
    overlay: str = ""      # short on-screen text over B-roll
    image: str = ""


def build(script: dict, timing: dict, style: dict, screens_dir=None) -> list[Shot]:
    max_clip = settings.load()["assets"]["max_clip_seconds"]
    times = {t["id"]: t for t in timing["scenes"]}
    shots: list[Shot] = []

    def add(**kw):
        shots.append(Shot(index=len(shots), **kw))

    for sc in script["scenes"]:
        t = times[sc["id"]]
        dur = max(round(t["end"] - t["start"], 3), 0.5)
        vis = sc["visual"]
        text = sc["on_screen_text"].strip()
        kind = vis["type"]
        if kind == "chart" and vis["chart"]["kind"] != "none" and vis["chart"]["values"]:
            add(scene_id=sc["id"], kind="chart", seconds=dur, chart=vis["chart"])
        elif kind == "stock" and vis["query"].strip():
            remaining = dur
            # Graphic-heavy styles open a long B-roll scene on its key words.
            if style["broll_ratio"] < 0.4 and text and dur > 2 * max_clip:
                add(scene_id=sc["id"], kind="text", seconds=2.5, text=text)
                remaining -= 2.5
            n = max(1, math.ceil(remaining / max_clip))
            for k in range(n):
                seg = round(remaining / n, 3)
                add(scene_id=sc["id"], kind="stock", seconds=seg, query=vis["query"],
                    text=text, overlay=text if k == 0 else "")
        elif kind == "screenshot" and screens_dir is not None:
            img = next((p for p in screens_dir.glob(f"{sc['id']}.*")
                        if p.suffix.lower() in {".png", ".jpg", ".jpeg"}), None)
            if img:
                add(scene_id=sc["id"], kind="screenshot", seconds=dur, image=str(img))
            else:
                add(scene_id=sc["id"], kind="text", seconds=dur, text=text or "…")
        else:
            # kinetic_text, and (Phase 1) diagram/map render as text cards.
            add(scene_id=sc["id"], kind="text", seconds=dur, text=text or "…")
    return quantize(shots)


def quantize(shots: list[Shot], fps: int = 30) -> list[Shot]:
    """Snap shot boundaries to whole frames on the absolute timeline, so the cut never drifts
    from the voice-over: the cumulative error stays under one frame however many shots there are."""
    t = 0.0
    for sh in shots:
        frames = round((t + sh.seconds) * fps) - round(t * fps)
        t += sh.seconds
        sh.seconds = max(frames, 1) / fps
    return shots
