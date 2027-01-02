"""Generated visuals: animated charts (matplotlib) and kinetic text / diagram cards (FFmpeg drawtext).
All of them are language-neutral: numbers, symbols and at most a few simple English words."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.animation import FFMpegWriter, FuncAnimation  # noqa: E402

from pipeline import ffmpeg, settings  # noqa: E402


def _font(style: dict) -> str:
    path = settings.path(settings.load()["assets"]["fonts_dir"], style["font"])
    if not path.is_file():
        path = Path(matplotlib.get_data_path()) / "fonts" / "ttf" / Path(style["font"]).name
    return "'" + path.as_posix().replace(":", r"\:") + "'"


def fmt_number(v: float) -> str:
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}".rstrip("0").rstrip(".")


def chart(spec: dict, style: dict, seconds: float, dst: Path, source_label: str = "") -> Path:
    """Bars grow / line draws over the first 60% of the shot, then holds."""
    fps = 30
    frames = max(int(seconds * fps), 1)
    grow = max(int(frames * 0.6), 1)
    fig, ax = plt.subplots(figsize=(19.2, 10.8), dpi=100)
    fig.patch.set_facecolor(style["bg"])
    ax.set_facecolor(style["bg"])
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(style["fg"])
    ax.tick_params(colors=style["fg"], labelsize=26)
    ax.set_title(spec.get("title", ""), color=style["fg"], fontsize=40, pad=30, fontweight="bold")
    labels, values = spec["labels"], [float(v) for v in spec["values"]]
    top = max(values + [0]) * 1.18 or 1
    unit = spec.get("unit", "")
    if source_label:
        fig.text(0.99, 0.02, f"Source: {source_label}", color=style["fg"], fontsize=16, ha="right", alpha=0.7)

    if spec["kind"] == "bar":
        bars = ax.bar(labels, [0] * len(values), color=style["accent"])
        texts = [ax.text(i, 0, "", ha="center", va="bottom", color=style["fg"], fontsize=32, fontweight="bold")
                 for i in range(len(values))]
        ax.set_ylim(0, top)

        def update(f):
            k = min(f / grow, 1.0)
            ease = 1 - (1 - k) ** 3
            for b, t, v in zip(bars, texts, values):
                b.set_height(v * ease)
                t.set_y(v * ease)
                t.set_text(f"{unit}{fmt_number(v)}" if k >= 1 else "")
            return [*bars, *texts]
    else:
        xs = list(range(len(values)))
        (line,) = ax.plot([], [], color=style["accent"], linewidth=6)
        ax.set_xlim(-0.2, max(len(values) - 1, 1) + 0.2)
        ax.set_ylim(min(values + [0]) * 1.1, top)
        ax.set_xticks(xs, labels)

        def update(f):
            k = min(f / grow, 1.0)
            n = max(1, int(round(k * len(values))))
            line.set_data(xs[:n], values[:n])
            return [line]

    anim = FuncAnimation(fig, update, frames=frames, blit=False)
    anim.save(str(dst), writer=FFMpegWriter(fps=fps, codec=ffmpeg.encoder(), extra_args=ffmpeg.video_out()[2:]))
    plt.close(fig)
    return dst


def text_card(text: str, style: dict, seconds: float, dst: Path, subtitle: str = "") -> Path:
    """Big centred words that fade and rise in; used for kinetic text, diagrams and end screens."""
    font = _font(style)
    bg = style["bg"].lstrip("#")
    t = ffmpeg.escape_text(text[:60] or " ")
    vf = (f"drawtext=fontfile={font}:text='{t}':fontcolor={style['fg']}:fontsize=120:"
          "x=(w-tw)/2:y=(h-th)/2+40*max(0\\,1-t/0.5):alpha='min(1\\,t/0.5)'")
    if subtitle:
        st = ffmpeg.escape_text(subtitle[:80])
        vf += (f",drawtext=fontfile={font}:text='{st}':fontcolor={style['accent']}:fontsize=48:"
               "x=(w-tw)/2:y=(h/2)+120:alpha='min(1\\,max(0\\,(t-0.4)/0.5))'")
    ffmpeg.run(["-f", "lavfi", "-i", f"color=c=0x{bg}:s=1920x1080:d={seconds}:r=30", "-vf", vf,
                "-t", f"{seconds}", *ffmpeg.video_out(), dst])
    return dst


def screenshot(image: Path, style: dict, seconds: float, dst: Path) -> Path:
    """A screenshot you supplied, framed on the style background with a slow push-in."""
    bg = style["bg"].lstrip("#")
    frames = int(seconds * 30)
    ffmpeg.run(["-loop", "1", "-i", image, "-f", "lavfi", "-i", f"color=c=0x{bg}:s=1920x1080:d={seconds}:r=30",
                "-filter_complex",
                f"[0]scale=1600:900:force_original_aspect_ratio=decrease,zoompan=z='1+0.04*on/{frames}':d={frames}"
                ":s=1600x900:fps=30[s];[1][s]overlay=(W-w)/2:(H-h)/2",
                "-t", f"{seconds}", *ffmpeg.video_out(), dst])
    return dst
