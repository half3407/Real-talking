"""Bake pixel portraits toward a Stardew Valley-like look.

默认 (星露谷感):
  - 逻辑分辨率 48x48 (游戏立绘常见 ~64, 略糙一点更「农场像素」)
  - 约 18 色、无抖动
  - 压暗近黑描边
  - NEAREST 放大导出

用法:
  python scripts/bake_pixel_mid.py              # stardew 默认
  python scripts/bake_pixel_mid.py --logical 64 # 更接近原版立绘粒度
  python scripts/bake_pixel_mid.py --logical 80 --colors 40  # 更细
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageEnhance

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "frontend" / "public" / "personas"
IDS = ["gentle", "rational", "detective", "profit", "qiang"]


def to_stardew(im: Image.Image, logical: int, colors: int) -> Image.Image:
    im = im.convert("RGBA")
    w, h = im.size
    side = min(w, h)
    left = (w - side) // 2
    top = max(0, (h - side) // 2 - side // 12)
    im = im.crop((left, top, left + side, top + side))
    small = im.resize((logical, logical), Image.Resampling.BOX)
    bg = Image.new("RGBA", small.size, (250, 240, 220, 255))
    comp = Image.alpha_composite(bg, small.convert("RGBA")).convert("RGB")
    comp = ImageEnhance.Contrast(comp).enhance(1.15)
    comp = ImageEnhance.Color(comp).enhance(0.92)
    q = comp.quantize(
        colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
    )
    out_im = q.convert("RGBA")
    px = out_im.load()
    for y in range(logical):
        for x in range(logical):
            r, g, b, a = px[x, y]
            if r + g + b < 90:
                px[x, y] = (20, 16, 16, 255)
    return out_im


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--logical", type=int, default=48, help="pixel grid (48 stardew-ish, 64 SV-like)")
    ap.add_argument("--colors", type=int, default=18, help="palette size")
    ap.add_argument("--scale", type=int, default=3, help="NEAREST upscale for portrait.png")
    args = ap.parse_args()

    for pid in IDS:
        d = OUT / pid
        src = d / "source_hi.png"
        if not src.exists():
            src = d / "portrait.png"
        if not src.exists():
            print("skip", pid, "(no source)")
            continue
        hi = Image.open(src)
        mid = to_stardew(hi, args.logical, args.colors)
        mid.save(d / "card.png", optimize=True)
        big = mid.resize(
            (args.logical * args.scale, args.logical * args.scale),
            Image.Resampling.NEAREST,
        )
        big.save(d / "portrait.png", optimize=True)
        print(f"{pid}: {args.logical}px / {args.colors}c -> x{args.scale}")


if __name__ == "__main__":
    main()
