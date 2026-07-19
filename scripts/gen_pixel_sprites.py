"""Generate 32x32 pixel persona sprite sheets (idle + talk) for Real Talking.

Output: frontend/public/personas/<id>/idle.png and talk.png
Each sheet is 4 frames wide: frameW*4 x frameH.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "frontend" / "public" / "personas"
FW, FH = 32, 32
FRAMES = 4


def rgba(h: str, a: int = 255) -> tuple[int, int, int, int]:
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def new_frame() -> Image.Image:
    return Image.new("RGBA", (FW, FH), (0, 0, 0, 0))


def px(img: Image.Image, x: int, y: int, c: tuple[int, int, int, int]) -> None:
    if 0 <= x < FW and 0 <= y < FH and c[3] > 0:
        img.putpixel((x, y), c)


def fill_rect(img: Image.Image, x0: int, y0: int, w: int, h: int, c) -> None:
    for y in range(y0, y0 + h):
        for x in range(x0, x0 + w):
            px(img, x, y, c)


def fill_ellipse(img: Image.Image, cx: int, cy: int, rx: int, ry: int, c) -> None:
    for y in range(cy - ry, cy + ry + 1):
        for x in range(cx - rx, cx + rx + 1):
            if rx == 0 or ry == 0:
                continue
            if ((x - cx) ** 2) / (rx * rx) + ((y - cy) ** 2) / (ry * ry) <= 1.05:
                px(img, x, y, c)


def outline_ellipse(img: Image.Image, cx: int, cy: int, rx: int, ry: int, c) -> None:
    for y in range(cy - ry, cy + ry + 1):
        for x in range(cx - rx, cx + rx + 1):
            if rx == 0 or ry == 0:
                continue
            v = ((x - cx) ** 2) / (rx * rx) + ((y - cy) ** 2) / (ry * ry)
            if 0.75 <= v <= 1.08:
                px(img, x, y, c)


# ---------- shared body helpers ----------

def legs(img, x, foot_y, skin, pants, shoe, bob=0, spread=0):
    # left / right legs
    lx, rx = x - 3 - spread, x + 2 + spread
    fill_rect(img, lx, foot_y - 6 + bob, 3, 6, pants)
    fill_rect(img, rx, foot_y - 6 + bob, 3, 6, pants)
    fill_rect(img, lx, foot_y - 1 + bob, 3, 2, shoe)
    fill_rect(img, rx, foot_y - 1 + bob, 3, 2, shoe)


def torso(img, x, y, w, h, color):
    fill_rect(img, x - w // 2, y, w, h, color)


def arms(img, x, y, skin, sleeve, raise_l=0, raise_r=0, open_hand=False):
    # left arm
    fill_rect(img, x - 7, y + 1 - raise_l, 3, 5, sleeve)
    fill_rect(img, x - 7, y + 5 - raise_l, 3, 3, skin)
    if open_hand:
        fill_rect(img, x - 8, y + 7 - raise_l, 2, 2, skin)
    # right arm
    fill_rect(img, x + 4, y + 1 - raise_r, 3, 5, sleeve)
    fill_rect(img, x + 4, y + 5 - raise_r, 3, 3, skin)
    if open_hand:
        fill_rect(img, x + 6, y + 7 - raise_r, 2, 2, skin)


def face_base(img, cx, cy, skin, eye, blush=None, mouth="smile", mouth_open=False):
    fill_ellipse(img, cx, cy, 6, 6, skin)
    # eyes
    px(img, cx - 2, cy - 1, eye)
    px(img, cx + 2, cy - 1, eye)
    px(img, cx - 2, cy, eye)
    px(img, cx + 2, cy, eye)
    # eye highlight
    px(img, cx - 2, cy - 1, rgba("ffffff"))
    px(img, cx + 2, cy - 1, rgba("ffffff"))
    if blush:
        px(img, cx - 4, cy + 1, blush)
        px(img, cx + 4, cy + 1, blush)
    if mouth_open:
        fill_rect(img, cx - 1, cy + 2, 3, 2, rgba("5a2a2a"))
        px(img, cx, cy + 2, rgba("ff8a9a"))
    elif mouth == "smile":
        px(img, cx - 1, cy + 2, rgba("5a2a2a"))
        px(img, cx, cy + 3, rgba("5a2a2a"))
        px(img, cx + 1, cy + 2, rgba("5a2a2a"))
    elif mouth == "flat":
        fill_rect(img, cx - 1, cy + 2, 3, 1, rgba("5a2a2a"))
    elif mouth == "smirk":
        px(img, cx - 1, cy + 2, rgba("5a2a2a"))
        px(img, cx, cy + 2, rgba("5a2a2a"))
        px(img, cx + 1, cy + 1, rgba("5a2a2a"))
    elif mouth == "line":
        fill_rect(img, cx - 2, cy + 2, 4, 1, rgba("3a3a3a"))


# ---------- characters ----------

def draw_gentle(frame: int, talk: bool) -> Image.Image:
    """Yuzuha — soft high-school baker vibe, pink apron."""
    img = new_frame()
    bob = [0, -1, 0, 1][frame % 4]
    skin = rgba("ffd4b8")
    hair = rgba("f2b56b")
    hair_d = rgba("d4924a")
    dress = rgba("fff0f5")
    apron = rgba("ff9eb5")
    shoe = rgba("c48b6a")
    eye = rgba("5a3a2a")
    blush = rgba("ffb0c0")
    cx, base = 16, 28 + bob

    legs(img, cx, base, skin, rgba("f5d0c8"), shoe, bob=0)
    torso(img, cx, 16 + bob, 10, 8, dress)
    fill_rect(img, cx - 5, 18 + bob, 10, 5, apron)
    # apron straps
    px(img, cx - 3, 16 + bob, apron)
    px(img, cx + 2, 16 + bob, apron)
    raise_r = 2 if talk and frame % 2 else 0
    arms(img, cx, 16 + bob, skin, dress, raise_r=raise_r, open_hand=talk)
    # head
    hy = 10 + bob
    face_base(img, cx, hy, skin, eye, blush=blush, mouth="smile", mouth_open=talk and frame % 2 == 0)
    # hair bob
    fill_ellipse(img, cx, hy - 3, 7, 5, hair)
    fill_rect(img, cx - 7, hy - 2, 3, 6, hair)
    fill_rect(img, cx + 5, hy - 2, 3, 6, hair)
    fill_rect(img, cx - 6, hy - 5, 12, 3, hair_d)
    # bunny hairpin
    fill_rect(img, cx + 3, hy - 6, 2, 3, rgba("ffffff"))
    fill_rect(img, cx + 5, hy - 6, 2, 3, rgba("ffffff"))
    px(img, cx + 4, hy - 4, rgba("ff8ab0"))
    # cheek sparkle when idle even frames
    if not talk and frame % 2 == 0:
        px(img, cx + 5, hy, rgba("ffffff"))
    return img


def draw_rational(frame: int, talk: bool) -> Image.Image:
    """Dr. Vito — coat, calm."""
    img = new_frame()
    bob = [0, 0, -1, 0][frame % 4]
    skin = rgba("f0c8a8")
    hair = rgba("3d3a45")
    coat = rgba("f4f6fa")
    shirt = rgba("d8e4f5")
    pants = rgba("4a5568")
    shoe = rgba("2d2d32")
    eye = rgba("2a2a30")
    cx, base = 16, 28 + bob

    legs(img, cx, base, skin, pants, shoe)
    torso(img, cx, 15 + bob, 11, 9, coat)
    fill_rect(img, cx - 2, 16 + bob, 4, 7, shirt)
    # lapels
    fill_rect(img, cx - 5, 15 + bob, 2, 6, rgba("e8ecf4"))
    fill_rect(img, cx + 3, 15 + bob, 2, 6, rgba("e8ecf4"))
    raise_r = 1 if talk else 0
    arms(img, cx, 15 + bob, skin, coat, raise_r=raise_r)
    # clipboard when talk
    if talk:
        fill_rect(img, cx + 6, 14 + bob - raise_r, 4, 6, rgba("e8dcc8"))
        fill_rect(img, cx + 7, 15 + bob - raise_r, 2, 1, rgba("6a90c0"))
        fill_rect(img, cx + 7, 17 + bob - raise_r, 2, 1, rgba("6a90c0"))
    hy = 9 + bob
    face_base(img, cx, hy, skin, eye, mouth="flat", mouth_open=talk and frame % 2 == 0)
    # short neat hair
    fill_ellipse(img, cx, hy - 3, 6, 4, hair)
    fill_rect(img, cx - 6, hy - 2, 12, 3, hair)
    # glasses
    outline_ellipse(img, cx - 2, hy - 1, 2, 2, rgba("2a2a30"))
    outline_ellipse(img, cx + 2, hy - 1, 2, 2, rgba("2a2a30"))
    fill_rect(img, cx - 1, hy - 1, 2, 1, rgba("2a2a30"))
    return img


def draw_detective(frame: int, talk: bool) -> Image.Image:
    """Pierce — trench + hat, sharp."""
    img = new_frame()
    bob = [0, -1, 0, 0][frame % 4]
    skin = rgba("e8b898")
    hair = rgba("2a2430")
    coat = rgba("6b5a48")
    coat_d = rgba("4a3c30")
    pants = rgba("3a342e")
    shoe = rgba("1e1a16")
    eye = rgba("1a1a1a")
    cx, base = 16, 28 + bob

    legs(img, cx, base, skin, pants, shoe, spread=1)
    torso(img, cx, 14 + bob, 12, 10, coat)
    fill_rect(img, cx - 1, 15 + bob, 2, 8, coat_d)
    # collar
    fill_rect(img, cx - 5, 14 + bob, 3, 3, coat_d)
    fill_rect(img, cx + 2, 14 + bob, 3, 3, coat_d)
    raise_r = 2 if talk and frame in (1, 2) else 0
    arms(img, cx, 15 + bob, skin, coat, raise_r=raise_r)
    if talk:
        # pointing finger
        fill_rect(img, cx + 6, 12 + bob - raise_r, 4, 2, skin)
    hy = 10 + bob
    face_base(img, cx, hy, skin, eye, mouth="line", mouth_open=talk and frame % 2 == 0)
    fill_ellipse(img, cx, hy - 2, 5, 3, hair)
    # fedora
    fill_ellipse(img, cx, hy - 5, 8, 3, rgba("2c241c"))
    fill_rect(img, cx - 4, hy - 8, 8, 4, rgba("3a3028"))
    fill_rect(img, cx - 5, hy - 5, 10, 2, rgba("2c241c"))
    fill_rect(img, cx - 3, hy - 6, 6, 1, rgba("8a3030"))  # band
    # shadow eyes (stern)
    fill_rect(img, cx - 4, hy - 2, 3, 1, rgba("000000", 60))
    fill_rect(img, cx + 1, hy - 2, 3, 1, rgba("000000", 60))
    return img


def draw_profit(frame: int, talk: bool) -> Image.Image:
    """Mercer — suit + gold."""
    img = new_frame()
    bob = [0, 0, 0, -1][frame % 4]
    skin = rgba("f5c9a8")
    hair = rgba("1a1a1e")
    suit = rgba("1e2433")
    shirt = rgba("f0f2f5")
    tie = rgba("c9a227")
    pants = rgba("151922")
    shoe = rgba("0d0d10")
    eye = rgba("1a1a1a")
    cx, base = 16, 28 + bob

    legs(img, cx, base, skin, pants, shoe)
    torso(img, cx, 15 + bob, 10, 9, suit)
    fill_rect(img, cx - 2, 15 + bob, 4, 8, shirt)
    fill_rect(img, cx - 1, 16 + bob, 2, 6, tie)
    raise_r = 1 if talk else 0
    arms(img, cx, 15 + bob, skin, suit, raise_r=raise_r)
    if talk:
        # gold coin / chart
        fill_ellipse(img, cx + 8, 16 + bob - raise_r, 3, 3, rgba("e8c547"))
        px(img, cx + 8, 16 + bob - raise_r, rgba("fff3a0"))
    hy = 9 + bob
    face_base(img, cx, hy, skin, eye, mouth="smirk", mouth_open=talk and frame % 2 == 0)
    # slick hair
    fill_ellipse(img, cx, hy - 3, 6, 4, hair)
    fill_rect(img, cx - 6, hy - 1, 12, 2, hair)
    fill_rect(img, cx + 3, hy - 4, 4, 2, hair)  # side part slick
    # ear
    px(img, cx - 6, hy, skin)
    return img


def draw_qiang(frame: int, talk: bool) -> Image.Image:
    """BrotherQiang — casual, beard, cap."""
    img = new_frame()
    bob = [0, -1, 0, 1][frame % 4]
    skin = rgba("e0a888")
    hair = rgba("3b2a22")
    beard = rgba("4a3428")
    shirt = rgba("3d6b4f")
    pants = rgba("3a3a42")
    shoe = rgba("2a2218")
    eye = rgba("2a1a12")
    cx, base = 16, 28 + bob

    legs(img, cx, base, skin, pants, shoe, spread=frame % 2)
    torso(img, cx, 15 + bob, 12, 9, shirt)
    # open collar
    fill_rect(img, cx - 2, 15 + bob, 4, 3, skin)
    raise_l = 2 if talk and frame % 2 else 0
    arms(img, cx, 15 + bob, skin, shirt, raise_l=raise_l, open_hand=talk)
    hy = 10 + bob
    face_base(img, cx, hy, skin, eye, mouth="smirk", mouth_open=talk and frame % 2 == 0)
    # messy hair + cap
    fill_ellipse(img, cx, hy - 2, 6, 4, hair)
    fill_ellipse(img, cx, hy - 5, 7, 3, rgba("2f4a38"))
    fill_rect(img, cx - 6, hy - 5, 12, 2, rgba("2f4a38"))
    fill_rect(img, cx + 2, hy - 4, 6, 2, rgba("253a2c"))  # brim
    # beard
    fill_rect(img, cx - 3, hy + 2, 7, 2, beard)
    fill_rect(img, cx - 2, hy + 4, 5, 2, beard)
    px(img, cx - 3, hy + 1, beard)
    px(img, cx + 3, hy + 1, beard)
    # cigarette vibe (tiny stick, decorative)
    if not talk:
        fill_rect(img, cx + 5, hy + 3, 3, 1, rgba("e8dcc8"))
        px(img, cx + 8, hy + 3, rgba("ff6a3a"))
    return img


DRAWERS = {
    "gentle": draw_gentle,
    "rational": draw_rational,
    "detective": draw_detective,
    "profit": draw_profit,
    "qiang": draw_qiang,
}


def sheet(drawer, talk: bool) -> Image.Image:
    sheet_img = Image.new("RGBA", (FW * FRAMES, FH), (0, 0, 0, 0))
    for i in range(FRAMES):
        fr = drawer(i, talk)
        sheet_img.paste(fr, (i * FW, 0), fr)
    return sheet_img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for pid, drawer in DRAWERS.items():
        d = OUT / pid
        d.mkdir(parents=True, exist_ok=True)
        idle = sheet(drawer, talk=False)
        talk = sheet(drawer, talk=True)
        # Nearest-neighbor scale x2 for crisper display (optional export size 64 logical via CSS)
        idle.save(d / "idle.png")
        talk.save(d / "talk.png")
        # also preview single first frame
        drawer(0, False).save(d / "preview.png")
        print(f"wrote {d}/idle.png talk.png ({FW}x{FH} x {FRAMES})")
    meta = OUT / "meta.json"
    meta.write_text(
        '{\n  "frameW": 32,\n  "frameH": 32,\n  "frames": 4,\n  "fps": 6,\n'
        '  "personas": ["gentle","rational","detective","profit","qiang"]\n}\n',
        encoding="utf-8",
    )
    print("done ->", OUT)


if __name__ == "__main__":
    main()
