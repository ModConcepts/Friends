#!/usr/bin/env python3
"""1.1.0: the MPC's Sounds-browser tile (270 x 110) and Track Edit icon (64 x 64), as Mates 1.4.
Run once; the PNGs are committed in browser_images/."""
import math
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "browser_images")
S = 4
LANES = ["#4FD1C5", "#5AB0FF", "#8C9BFF", "#C9A0FF", "#FF6FB5", "#FF7A59", "#F5C542", "#A8E05F"]


def hexc(h, a=255):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (a,)


def tile():
    w, h = 270, 110
    img = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=10 * S, fill=255)
    bg = Image.new("RGBA", img.size, hexc("#14171C"))
    gd = ImageDraw.Draw(bg)
    lines = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(lines)
    for l in reversed(range(8)):          # the SIGNS lanes, spread by an eighth of a cycle
        pts = [(x * S, (h / 2 - 38 * math.sin(2 * math.pi * (1.4 * x / w + l / 8))) * S) for x in range(0, w + 1, 2)]
        ld.line(pts, fill=hexc(LANES[l], 200), width=int(2.2 * S), joint="curve")
    glow = lines.filter(ImageFilter.GaussianBlur(3 * S))
    bg.alpha_composite(glow)
    bg.alpha_composite(lines)
    shade = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shade).rounded_rectangle([20 * S, 32 * S, (w - 20) * S, (h - 32) * S], radius=14 * S,
                                            fill=(8, 10, 12, 150))
    bg.alpha_composite(shade.filter(ImageFilter.GaussianBlur(8 * S)))
    f = ImageFont.truetype(os.path.join(HERE, "fonts", "FiraSans-Bold.ttf"), 40 * S)
    d = ImageDraw.Draw(bg)
    d.text((w * S / 2 + 2 * S, h * S / 2 + 3 * S), "FRIENDS", font=f, fill=(0, 0, 0, 160), anchor="mm")
    d.text((w * S / 2, h * S / 2), "FRIENDS", font=f, fill=(255, 255, 255, 255), anchor="mm")
    img.paste(bg, (0, 0), mask)
    return img.resize((w, h), Image.LANCZOS)


def icon():
    n = 64
    img = Image.new("RGBA", (n * S, n * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([2 * S, 2 * S, (n - 2) * S, (n - 2) * S], fill=hexc("#1C7F77"))
    d.ellipse([5 * S, 5 * S, (n - 5) * S, (n - 5) * S], fill=hexc("#3DD6C6"))
    c = n / 2
    d.line([((c - 12) * S, c * S), ((c + 10) * S, c * S)], fill=hexc("#FFFFFF"), width=5 * S)
    d.line([((c + 1) * S, (c - 10) * S), ((c + 11) * S, c * S), ((c + 1) * S, (c + 10) * S)],
           fill=hexc("#FFFFFF"), width=5 * S, joint="curve")
    return img.resize((n, n), Image.LANCZOS)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    tile().save(os.path.join(OUT, "soundsmode.png"))
    icon().save(os.path.join(OUT, "trackedit.png"))
    print("browser_images: soundsmode.png, trackedit.png")
