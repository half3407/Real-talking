"""From each personas/*/card.png build idle.png & talk.png (4-frame sheets).

idle: bob + blink
talk: bob + mouth open

  python scripts/gen_sprite_anim.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1] / "frontend" / "public" / "personas"
FW = FH = 64
FRAMES = 4
IDS = ["gentle", "rational", "detective", "profit", "qiang"]


def shift(im: Image.Image, dy: int = 0) -> Image.Image:
    out = Image.new("RGBA", im.size, (0, 0, 0, 0))
    out.paste(im, (0, dy), im)
    return out


def blink(im: Image.Image) -> Image.Image:
    out = im.copy()
    px = out.load()
    for y in range(22, 29):
        for x in range(20, 44):
            r, g, b, a = px[x, y]
            if a < 200:
                continue
            if 40 < r + g + b < 500 and abs(r - g) < 80 and y in (25, 26):
                px[x, y] = (max(0, r // 3), max(0, g // 3), max(0, b // 3), a)
    return out


def talk_mouth(im: Image.Image, open_amt: int = 1) -> Image.Image:
    out = im.copy()
    px = out.load()
    cy = 36 + open_amt
    for y in range(34, 42):
        for x in range(27, 38):
            r, g, b, a = px[x, y]
            if a < 200:
                continue
            if r > 120 and g > 80 and b > 60 and r > b:
                if abs(y - cy) <= open_amt and abs(x - 32) <= (3 + open_amt):
                    px[x, y] = (max(20, r // 4), max(10, g // 5), max(10, b // 5), a)
    return out


def sheet(frames: list[Image.Image]) -> Image.Image:
    s = Image.new("RGBA", (FW * FRAMES, FH), (0, 0, 0, 0))
    for i, fr in enumerate(frames):
        s.paste(fr, (i * FW, 0), fr)
    return s


def main() -> None:
    for pid in IDS:
        d = ROOT / pid
        base = Image.open(d / "card.png").convert("RGBA")
        if base.size != (64, 64):
            base = base.resize((64, 64), Image.Resampling.NEAREST)
        idle_frames = [
            shift(base, 0),
            shift(base, -1),
            shift(base, 0),
            shift(blink(base), 1),
        ]
        talk_frames = [
            shift(talk_mouth(base, 1), 0),
            shift(talk_mouth(base, 2), -1),
            shift(talk_mouth(base, 1), 0),
            shift(talk_mouth(base, 2), 1),
        ]
        sheet(idle_frames).save(d / "idle.png", optimize=True)
        sheet(talk_frames).save(d / "talk.png", optimize=True)
        print(pid, "ok")


if __name__ == "__main__":
    main()
