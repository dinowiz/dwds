"""Draws the DWDS icon: a vinyl record on a rose-to-plum tile, with a download arrow on its label.

Needs Pillow (pip install pillow). Run from the DWDS folder:  py -3 build\\make_icon.py
Writes icon.ico (16-256 px) and logo.png (the 44 px header logo). Then run build\\build.py to put
the new icon on DWDS.exe.
"""
from pathlib import Path
import math
from PIL import Image, ImageDraw, ImageFilter

S = 1024


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def render():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # Tile: diagonal gradient rose -> plum, rounded.
    grad = Image.new("RGBA", (S, S))
    top, bottom = (244, 63, 94), (88, 28, 135)
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x * 0.35 + y * 0.65) / S
            px[x, y] = lerp(top, bottom, min(max(t, 0), 1)) + (255,)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=230, fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    # Record: soft shadow, near-black disc, grooves, sheen.
    cx, cy, r = S * 0.5, S * 0.53, S * 0.36
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).ellipse((cx - r, cy - r + 22, cx + r, cy + r + 22), fill=(30, 0, 30, 120))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(26)))
    d = ImageDraw.Draw(img)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(22, 14, 26, 255))
    for k in range(6):
        gr = r * (0.93 - k * 0.075)
        d.ellipse((cx - gr, cy - gr, cx + gr, cy + gr), outline=(52, 38, 60, 255), width=6)
    sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sheen)
    sd.pieslice((cx - r, cy - r, cx + r, cy + r), 200, 245, fill=(255, 255, 255, 34))
    sd.pieslice((cx - r, cy - r, cx + r, cy + r), 20, 65, fill=(255, 255, 255, 22))
    img.alpha_composite(sheen)
    d = ImageDraw.Draw(img)
    # Label: white disc with a rose download arrow cut into it.
    lr = r * 0.46
    d.ellipse((cx - lr, cy - lr, cx + lr, cy + lr), fill=(255, 255, 255, 255))
    arrow = (225, 29, 72, 255)
    w = lr * 0.30
    d.rounded_rectangle((cx - w / 2, cy - lr * 0.62, cx + w / 2, cy + lr * 0.12), radius=w * 0.35, fill=arrow)
    head = lr * 0.62
    d.polygon([(cx - head, cy - lr * 0.05), (cx + head, cy - lr * 0.05), (cx, cy + lr * 0.62)], fill=arrow)
    # Sparkle top-right: the "wiz".
    sx, sy, s = S * 0.80, S * 0.19, S * 0.085
    star = []
    for i in range(8):
        a = math.pi / 4 * i - math.pi / 2
        rad = s if i % 2 == 0 else s * 0.28
        star.append((sx + rad * math.cos(a), sy + rad * math.sin(a)))
    d.polygon(star, fill=(255, 241, 242, 255))
    return img


APP = Path(__file__).resolve().parent.parent
big = render()
sizes = [16, 24, 32, 48, 64, 128, 256]
frames = [big.resize((n, n), Image.LANCZOS) for n in sizes]
frames[-1].save(APP / "icon.ico", sizes=[(n, n) for n in sizes], append_images=frames[:-1])
big.resize((44, 44), Image.LANCZOS).save(APP / "logo.png")
print("ok")
