"""Rule 3: rotate structure, intro style, pacing and visual style between videos."""
from __future__ import annotations

from collections import Counter

from pipeline import db, settings
from pipeline.db import Video, select


def pick(exclude_video: str | None = None, force_new_style: str | None = None) -> dict:
    var = settings.load()["variation"]
    styles = list(settings.load()["visual_styles"])
    with db.session() as s:
        recent = s.scalars(select(Video).where(Video.structure != "", Video.id != (exclude_video or ""))
                           .order_by(Video.created_at.desc()).limit(12)).all()

    def least_used(options: list[str], used: list[str], block: set[str]) -> str:
        counts = Counter(used)
        allowed = [o for o in options if o not in block] or options
        # Least used overall, ties broken by longest since last use, then list order.
        last_seen = {o: (used.index(o) if o in used else len(used) + 1) for o in allowed}
        return min(allowed, key=lambda o: (counts[o], -last_seen[o], options.index(o)))

    n = var["avoid_repeat_within"]
    structures = [v.structure for v in recent]
    last = recent[0] if recent else None
    style_block = {last.visual_style} if last else set()
    if force_new_style:
        style_block.add(force_new_style)
    return {
        "structure": least_used(var["structures"], structures, set(structures[:n])),
        "intro_style": least_used(var["intro_styles"], [v.intro_style for v in recent],
                                  {last.intro_style} if last else set()),
        "pacing": least_used(var["pacings"], [v.pacing for v in recent], {last.pacing} if last else set()),
        "visual_style": least_used(styles, [v.visual_style for v in recent], style_block),
    }


def next_style(current: str) -> str:
    """A different visual style for a re-render."""
    styles = list(settings.load()["visual_styles"])
    return styles[(styles.index(current) + 1) % len(styles)] if current in styles else styles[0]
