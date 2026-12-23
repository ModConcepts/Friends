#!/usr/bin/env python3
"""Build Friends' MPC skin (TUI.json, Q-Links.json and every image) into ../skins/.

The pages are the agreed mock-up (design/pages/*.png: the mock-up rendered at 2x with every live
element left out, the same pictures the desktop editor uses). Element positions come from
src/ui_layout.h; FLTR and REPEATER's Q-Link cards are laid out here. On the MPC:

  F1 COSC      OSC A, OSC B, WAVEFOLDER modules
  F2 FLTRVCA   OSC MIX, WASP, ENVELOPES (ADSR 1 filter, ADSR 2 VCA) and DEPTHS modules
  F3 ECHO
  F6 LFO       8 lanes (was SIGNS); lane rows are Q-Link banks 2 and 3 (each lane's destination)
  F5 REPEATER  four sequences, each step showing the note it plays; press again for ROUTE REP
  F6 FG        FG, press again for ROUTE FG

Moving pictures are film strips bound to the plugin's 'View ...' parameters (Friends.cpp
writeDisplays); their frame layouts must match it. The MPC draws images at their own size, so
every component's bounds equal its image.

Run:  python3 design/build_skin.py   (needs Pillow)
"""
import json
import math
import os
import random
import re
import shutil
import zlib

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "skins")
W, H = 1280, 628
OFF = 6            # the mock-up pages are 640 tall: drop 6 px at the top and the bottom
S = 2              # supersampling

CREAM, DIM, FAINT, LINE, DISP, PANEL, DARK, BG = (
    "#ECE8E0", "#A3A9B1", "#8A9099", "#2A2E35", "#0B0D10", "#16191E", "#101215", "#0E1013")
CARD_FILL, CARD_LINE = "#16191E", "#272B32"


def hexc(h, a=255):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def argb(h, a=255):
    r, g, b, _ = hexc(h)
    return "%02x%02x%02x%02x" % (a, r, g, b)


def hx(c):
    return "#%06X" % c


_fonts = {}


def F(style, px, scale=S):
    key = (style, px, scale)
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(os.path.join(HERE, "fonts", "FiraSans-%s.ttf" % style), int(round(px * scale)))
    return _fonts[key]


def canvas(w, h, fill=(0, 0, 0, 0)):
    return Image.new("RGBA", (int(round(w * S)), int(round(h * S))), fill)


def finish(img, w=None, h=None):
    w = int(round(w)) if w else img.width // S
    h = int(round(h)) if h else img.height // S
    return img.resize((w, h), Image.LANCZOS)


def rr(d, box, r, fill=None, outline=None, width=1):
    d.rounded_rectangle([v * S for v in box], radius=r * S, fill=fill, outline=outline, width=int(round(width * S)))


def text(d, xy, s, font, fill, anchor="la", spacing=0.0, scale=S):
    """Text with letter spacing (points). anchor: l/m/r + a/m/s."""
    x, y = xy[0] * scale, xy[1] * scale
    if not spacing:
        d.text((x, y), s, font=font, fill=fill, anchor=anchor)
        return
    widths = [d.textlength(c, font=font) for c in s]
    total = sum(widths) + spacing * scale * (len(s) - 1)
    if anchor[0] == "m":
        x -= total / 2
    elif anchor[0] == "r":
        x -= total
    for c, w in zip(s, widths):
        d.text((x, y), c, font=font, fill=fill, anchor="l" + anchor[1])
        x += w + spacing * scale


# ============================================================ the mock-up's layout
EL_RE = re.compile(r'\{(\d+),(\d+),([-\d.]+)f,([-\d.]+)f,([-\d.]+)f,([-\d.]+)f,"([^"]*)",(-?\d+),0x([0-9A-Fa-f]+),(\d+),'
                   r'(\d+),(\d+),(\d+),([-\d.]+)f,(\d+),"([^"]*)",([-\d.]+)f\}')


def load_layout():
    src = open(os.path.join(ROOT, "src", "ui_layout.h"), encoding="utf-8").read()
    els = []
    for m in EL_RE.finditer(src):
        g = m.groups()
        els.append(dict(page=int(g[0]), type=int(g[1]), x=float(g[2]), y=float(g[3]) - OFF, w=float(g[4]),
                        h=float(g[5]), param=g[6], value=int(g[7]), col=hx(int(g[8], 16)), flags=int(g[9]),
                        fs=int(g[10]), fw=int(g[11]), center=int(g[12]), ls=float(g[13]), index=int(g[14]),
                        label=g[15], rad=float(g[16])))
    return els


PARAMS = json.load(open(os.path.join(ROOT, "build", "params.json")))["params"]
PIDX = {p["name"]: p["index"] for p in PARAMS}
PCHOICES = {p["name"]: p["choices"] for p in PARAMS}


def P(name):
    return "Parameter %d" % PIDX[name]


def n_choices(name):
    p = PARAMS[PIDX[name]]
    if p["choices"]:
        return len(p["choices"])
    if p["kind"] == "bool":
        return 2
    return INT_STEPS.get(name)


INT_STEPS = {"Zone": 8}          # int parameters shown as buttons: their number of values


# ============================================================ TUI.json building blocks
class Skin:
    def __init__(self):
        self.defs = {}
        self.images = {}
        self.tabs = []

    def image(self, name, img):
        if name not in self.images:
            if img.height > 12288:
                raise SystemExit("build_skin: %s is %d px tall; the MPC limit is 12288" % (name, img.height))
            self.images[name] = img
        return name

    def define(self, key, children, actions=(), ignore=False, bg="0"):
        if key not in self.defs:
            self.defs[key] = {
                "version": 4, "actions": list(actions),
                "backgroundData": {"version": 1, "focussed": {"version": 1, "colour": bg, "image": ""},
                                   "unfocussed": {"version": 1, "colour": bg, "image": ""}},
                "ignoreMousePresses": ignore, "disableCoarseDataWheel": False, "repeats": 1,
                "hideQLinkBounds": False, "componentsData": list(children)}
        return key


def action(on, handler, handle="Data", data=""):
    return {"version": 2, "onAction": on, "handler": handler, "handleName": handle, "additionalData": data,
            "handle remapping": {"version": 1, "map": []}}


def bounds(x, y, w, h, focus="No", when="Always", inval=None):
    return {"version": 2, "acceptsHWFocus": focus, "showWhenDataModelInvalid": "Show", "whenVisible": when,
            "boundsType": "Absolute", "bounds": "%g %g %g %g" % (round(x), round(y), round(w), round(h)),
            "additionalInvalidatingHandles": list(inval or [])}


def entry(type_, name, data, x, y, w, h, remap=None, **bkw):
    return {"version": 2,
            "componentData": {"version": 1, "name": name, "type": type_, "data": data},
            "handle remapping": {"version": 1, "map": [{"key": k, "value": v} for k, v in (remap or {}).items()]},
            "bounds": bounds(x, y, w, h, **bkw)}


def custom(key, name, x, y, w, h, handle=None, **bkw):
    return entry(key, name, {"version": 1, "handleName": "Data"}, x, y, w, h,
                 remap={"Data": handle} if handle else None, **bkw)


def focus_child(w, h, outline="00000000"):
    return entry("Focus", "Focus", {"version": 1, "backgroundColour": "00000000", "outlineColour": outline,
                                     "backgroundInset": 2.0, "outlineThickness": 0.0 if outline == "00000000" else 2.0},
                 0, 0, w, h, when="WhenFocussed")


def strip_child(file, frames, w, h):
    return entry("Knob", "Strip", {"version": 5, "knobType": "FilmStrip", "filmStrip": file, "numFrames": frames,
                                    "invert": False, "dragOrientation": "Vertical", "handleName": "Data"}, 0, 0, w, h)


def image_entry(file, x, y, w, h):
    return entry("Image", file, {"version": 2, "imageType": "Regular", "colour": "0", "image": file}, x, y, w, h)


def label_child(w, h, size, colour, just):
    return entry("Label", "Value", {
        "version": 1, "textStyle": {"version": 1, "font": {"version": 1, "name": "Titillium Web", "style": "SemiBold",
                                                            "height": float(size)},
                                    "colour": argb(colour), "justification": just, "case": "Original"},
        "type": "Value", "handleName": "Data"}, 0, 0, w, h)


KNOB_ACTIONS = [action("Mouse Down", "Q-Link"), action("Double Click", "Show Overlay", "", "knob overlay"),
                action("Enter Pressed", "Show Overlay", "", "knob overlay")]


def strip(frames_fn, n, w, h):
    """n frames drawn at 2x by frames_fn(i, img) into one vertical strip at 1x."""
    w, h = int(round(w)), int(round(h))
    out = Image.new("RGBA", (w, h * n), (0, 0, 0, 0))
    for i in range(n):
        img = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
        frames_fn(i, img)
        out.alpha_composite(img.resize((w, h), Image.LANCZOS), (0, i * h))
    return out


def knob(skin, file, img, x, y, param):
    skin.image(file, img)
    size = img.width
    frames = img.height // size
    key = skin.define("kn_" + file, [focus_child(size, size), strip_child(file, frames, size, size)],
                      actions=KNOB_ACTIONS)
    return custom(key, param, x, y, size, size, P(param), focus="Yes")


def view(skin, file, img, frames, x, y, param, name=None):
    skin.image(file, img)
    w, h = img.width, img.height // frames
    key = skin.define("vw_" + file, [strip_child(file, frames, w, h)], ignore=True)
    return custom(key, name or param, x, y, w, h, P(param))


def button(skin, on_file, on_img, off_file, off_img, bid, n, x, y, param):
    skin.image(on_file, on_img)
    skin.image(off_file, off_img)
    w, h = on_img.size
    key = skin.define("bt_%s_%d_%d" % (on_file, bid, n), [entry("Button", "Button", {
        "version": 2, "onImage": on_file, "offImage": off_file, "buttonId": bid, "numButtonsInGroup": n,
        "handleName": "Data", "gestureBehaviour": "Instant"}, 0, 0, w, h)],
        actions=[action("Mouse Down", "Q-Link")])
    return custom(key, param + " " + on_file, x, y, w, h, P(param))


def toggle(skin, on_file, on_img, off_file, off_img, x, y, param):
    skin.image(on_file, on_img)
    skin.image(off_file, off_img)
    w, h = on_img.size
    key = skin.define("tg_" + on_file, [focus_child(w, h), entry("Button", "Button", {
        "version": 2, "onImage": on_file, "offImage": off_file, "buttonId": 1, "numButtonsInGroup": 1,
        "handleName": "Data", "gestureBehaviour": "Instant"}, 0, 0, w, h)],
        actions=[action("Mouse Down", "Q-Link"), action("Enter Pressed", "Toggle Switch")])
    return custom(key, param + " toggle", x, y, w, h, P(param), focus="Yes")


def value_label(skin, x, y, w, h, param, size=15, colour=CREAM, center=True):
    just = "horizontallyCentred verticallyCentred" if center else "left verticallyCentred"
    w, h = int(round(w)), int(round(h))
    key = "lb_%dx%d_%g_%s_%d" % (w, h, size, colour.strip("#"), center)
    skin.define(key, [label_child(w, h, size, colour, just)], ignore=True)
    return custom(key, param + " value", x, y, w, h, P(param))


def select_box(skin, file, img, x, y, param, label_box, size=16, colour=CREAM):
    """A box that shows a parameter's value; touch it to put its Q-Link bank under the knobs,
    double-tap for the editor (destinations and other lists)."""
    skin.image(file, img)
    w, h = img.size
    lx, ly, lw, lh = label_box
    key = skin.define("sb_%s_%d_%d" % (file, lw, size), [
        image_entry(file, 0, 0, w, h), focus_child(w, h, argb(CREAM, 160)),
        entry("Label", "Value", {
            "version": 1, "textStyle": {"version": 1, "font": {"version": 1, "name": "Titillium Web",
                                                                "style": "SemiBold", "height": float(size)},
                                        "colour": argb(colour), "justification": "left verticallyCentred",
                                        "case": "Original"},
            "type": "Value", "handleName": "Data"}, lx, ly, lw, lh)],
        actions=KNOB_ACTIONS)
    return custom(key, param + " box", x, y, w, h, P(param), focus="Yes")


def rep_led(w, h, on):
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    col = "#4ADE80" if on else "#F0525A"
    rr(d, (0.5, 0.5, w - 0.5, h - 0.5), h / 2, fill=hexc("#111317"), outline=hexc("#2F333A"), width=1)
    cx, cy, r = 28, h / 2, 8
    g = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(g).ellipse([(cx - 14) * S, (cy - 14) * S, (cx + 14) * S, (cy + 14) * S], fill=hexc(col, 70 if on else 45))
    img.alpha_composite(g)
    d = ImageDraw.Draw(img)
    d.ellipse([(cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S], fill=hexc(col))
    text(d, (50, h / 2), "REPEATER " + ("ON" if on else "OFF"), F("SemiBold", 15), hexc(CREAM if on else DIM), "lm", 2.0)
    return finish(img)


REP_LED = (1040, 6, 218, 46)     # 1.3.1: bigger, easier to hit

# ---- 1.1.0 live rings (as Mates 1.4): an orange light round a knob shows where modulation plays it now
RING_N = 49          # frame 0: no light (nothing moves the knob); 1..48: the knob's travel (Friends.cpp kViewRing0)
RING_PAD = 9
RING_HUE = "#FF5A1F"
RING_PARAMS = {p["name"][len("View Ring "):] for p in PARAMS
               if p["name"].startswith("View Ring ") and not p["name"].startswith("View Ring -")}


def ring_frame(size, i, img):
    if i == 0:
        return
    full = size + 2 * RING_PAD
    v = (i - 1) / (RING_N - 2)
    c = full / 2
    R = size / 2 + 2
    ang = math.radians(135 + 270 * v)
    x, y = c + math.cos(ang) * R, c + math.sin(ang) * R
    g = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(g).ellipse([(x - 5.5) * S, (y - 5.5) * S, (x + 5.5) * S, (y + 5.5) * S], fill=hexc(RING_HUE, 230))
    img.alpha_composite(g.filter(ImageFilter.GaussianBlur(4 * S)))
    d = ImageDraw.Draw(img)
    for r, col in ((5.2, hexc("#2A1206")), (4.0, hexc(RING_HUE)), (1.8, hexc("#FFE7D6"))):
        d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], fill=col)


def add_rings(skin, comps):
    """Before every knob of a modulation destination: its ring (under it, so the knob keeps every touch)."""
    out = []
    for c in comps:
        cd = c.get("componentData", {})
        key = cd.get("name")
        if str(cd.get("type", "")).startswith("kn_") and key in RING_PARAMS:
            x, y, w, h = [float(v) for v in c["bounds"]["bounds"].split()]
            size = int(round(w))
            full = size + 2 * RING_PAD
            file = "ring_%d.png" % size
            if file not in skin.images:
                skin.image(file, strip(lambda i, img: ring_frame(size, i, img), RING_N, full, full))
            r = view(skin, file, skin.images[file], RING_N, x - RING_PAD, y - RING_PAD, "View Ring " + key,
                     "ring " + key)
            r["bounds"]["additionalInvalidatingHandles"] = list(c["bounds"]["additionalInvalidatingHandles"])
            out.append(r)
        out.append(c)
    return out


def tab(skin, name, fn_key, comps, qbounds, sub=0, closed=None, pickers=()):
    """closed: the picker handle that hides the page while a destination picker is open;
    pickers: the picker components, added last so they sit on top."""
    x_, y_, w_, h_ = REP_LED
    comps.append(toggle(skin, "rep_led_on.png", rep_led(w_, h_, True), "rep_led_off.png", rep_led(w_, h_, False),
                        x_, y_, "Repeater On"))
    if closed:
        for c in comps[1:]:
            c["bounds"]["additionalInvalidatingHandles"].append(closed)
    comps = add_rings(skin, comps) + list(pickers)
    key = skin.define("FRIENDS|%d|%d" % (fn_key, sub), comps, bg=argb(BG))
    skin.tabs.append({"version": 3, "tabName": name, "fnKeyIndex": fn_key, "fnKeySubIndex": sub,
                      "qlinkBoundsData": ["%g %g %g %g" % tuple(round(v) for v in b) for b in qbounds],
                      "componentName": key, "initialSize": "0 0 %d %d" % (W, H), "scale": 1.0})


# ============================================================ art
def knob_strip(size, col, bipolar, stepped, frames=61):
    def fr(i, img):
        v = i / (frames - 1)
        d = ImageDraw.Draw(img)
        s = size
        c = s / 2
        R = c - 4
        tw = max(3.0, s * 0.05)
        a = 135 + 270 * v

        def arc(a0, a1, colour):
            if a1 < a0:
                a0, a1 = a1, a0
            if a1 - a0 < 0.5:
                return
            box = [(c - R) * S, (c - R) * S, (c + R) * S, (c + R) * S]
            d.arc(box, a0, a1, fill=colour, width=int(round(tw * S)))
            for an in (a0, a1):
                r_ = math.radians(an)
                ex, ey = (c + R * math.cos(r_)) * S, (c + R * math.sin(r_)) * S
                rad = tw * S / 2
                d.ellipse([ex - rad, ey - rad, ex + rad, ey + rad], fill=colour)

        arc(135, 405, hexc("#262A31"))
        arc(270 if bipolar else 135, a, hexc(col))
        if stepped:
            for k in range(5):
                an = math.radians(135 + 270 * k / 4)
                px, py = c + (R + 0.1 * c + 2) * math.cos(an), c + (R + 0.1 * c + 2) * math.sin(an)
                d.ellipse([(px - 1.6) * S, (py - 1.6) * S, (px + 1.6) * S, (py + 1.6) * S], fill=hexc("#5C626B"))
        rk = R - tw - 4
        d.ellipse([(c - rk) * S, (c - rk) * S, (c + rk) * S, (c + rk) * S], fill=hexc("#24272D"),
                  outline=hexc("#40454C"), width=S)
        r2 = rk * 0.82
        d.ellipse([(c - r2) * S, (c - r2) * S, (c + r2) * S, (c + r2) * S], fill=hexc("#1B1E23"))
        ar = math.radians(a)
        d.line([((c + rk * 0.2 * math.cos(ar)) * S, (c + rk * 0.2 * math.sin(ar)) * S),
                ((c + rk * 0.85 * math.cos(ar)) * S, (c + rk * 0.85 * math.sin(ar)) * S)],
               fill=hexc("#F3F1EB"), width=int(round(max(2.0, s * 0.035) * S)))
    return strip(fr, frames, size, size)


def chip(w, h, label, on, col, rad=6.0, ring=None):
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    if on:
        rr(d, (0, 0, w, h), rad, fill=hexc(col), outline=hexc(ring) if ring else None, width=2 if ring else 1)
    else:
        rr(d, (0, 0, w, h), rad, fill=hexc("#1B1E23"), outline=hexc(LINE), width=1)
    text(d, (w / 2, h / 2), label, F("SemiBold", 12), hexc(DARK if on else DIM), "mm", 1.5)
    return finish(img)


def dest_box(w, h):
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    rr(d, (0, 0, w, h), 10, fill=hexc(DISP), outline=hexc(LINE), width=1)
    tx, ty = w - 28, h / 2 - 4.5
    d.polygon([(tx * S, ty * S), ((tx + 12) * S, ty * S), ((tx + 6) * S, (ty + 8) * S)], fill=hexc(DIM))
    return finish(img)


def wave_at(w, ph):
    ph -= math.floor(ph)
    if w == 0:
        return math.sin(2 * math.pi * ph)
    if w == 1:
        return 1 - 4 * abs(ph - 0.5)
    if w == 2:
        return 2 * ph - 1
    return 1.0 if ph < 0.5 else -1.0


def polyline(img, ys, w, h, col):
    d = ImageDraw.Draw(img)
    n = len(ys)
    pts = [((w * k / (n - 1)) * S, (h * 0.5 - ys[k] * h * 0.45) * S) for k in range(n)]
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).line(pts, fill=hexc(col, 28), width=8 * S, joint="curve")
    img.alpha_composite(glow)
    d.line(pts, fill=hexc(col), width=int(2.2 * S), joint="curve")


SHAPE_FR = 33      # must match Friends.cpp writeDisplays (View Shape A / B)


def shape_at(sv, ph):
    """Kobol-style SHAPE 0..4 (sine > tri > saw > square > skinny pulse), as Friends.cpp shapeOut."""
    ph -= math.floor(ph)
    pw = 0.5 - 0.45 * max(0.0, min(1.0, sv - 3))
    w = [math.cos(2 * math.pi * ph), 2 * abs(2 * ph - 1) - 1, 2 * ph - 1, 1.0 if ph >= 1 - pw else -1.0]
    if sv >= 3:
        return w[3]
    i = int(sv)
    f = sv - i
    return w[i] * (1 - f) + w[i + 1] * f


def shape_scope_strip(w, h, col):
    def fr(i, img):
        sv = i / (SHAPE_FR - 1) * 4
        polyline(img, [shape_at(sv, k / 360 * 2) for k in range(361)], w, h, col)
    return strip(fr, SHAPE_FR, w, h)


def wave_glyph(d, cx, cy, kind, col, ww=20, hh=10):
    pts = []
    for k in range(41):
        t = k / 40
        pts.append(((cx - ww / 2 + ww * t) * S, (cy - shape_at(kind, t) * hh / 2) * S))
    d.line(pts, fill=hexc(col), width=int(1.6 * S), joint="curve")


def scope_wave_strip(w, h, col):
    def fr(i, img):
        polyline(img, [wave_at(i, k / 240 * 2) for k in range(241)], w, h, col)
    return strip(fr, 4, w, h)


FOLD_AMP, FOLD_SYM = 16, 5      # must match Friends.cpp writeDisplays (View Fold)


def _omega(z):
    if z < -9:
        return math.exp(z)
    w = z - math.log(z) if z > 1 else 0.9 * math.log1p(math.exp(z)) + 1e-6
    for _ in range(3):
        w -= (w + math.log(w) - z) / (1 + 1 / w)
    return w


def folder_py(x, gain, shape, sym):
    """Friends.cpp folder(): four Lockhart cells in series, then the output drive."""
    nvt = 0.03 * 5.0 ** (1 - shape)
    v = (x + sym) * (0.9 + (gain - 1) * 1.25)
    for _ in range(4):
        v = 2 * nvt * (_omega((v - 1) / nvt) - _omega((-v - 1) / nvt)) - v
    v /= 0.67 + 0.26 * shape ** 0.7
    return math.tanh(1.2 * v) / 0.834


def fold_strip(w, h, col):
    def fr(i, img):
        amp = (i // FOLD_SYM) / (FOLD_AMP - 1) * 8.0
        sym = (i % FOLD_SYM) / (FOLD_SYM - 1) * 2 - 1
        g = 1 + amp / 8.0 * 7.0
        ys = [folder_py(math.sin(2 * math.pi * k / 240 * 2), g, 0.5, sym) for k in range(241)]
        polyline(img, ys, w, h, col)
    return strip(fr, FOLD_AMP * FOLD_SYM, w, h)


FG_RISE, FG_SLOPE, FG_LVL = 9, 7, 33     # must match writeDisplays (View FG n Shape / Level)


def fg_shape_strip(w, h, col):
    def fr(i, img):
        d = ImageDraw.Draw(img)
        rise = (i // FG_SLOPE) / (FG_RISE - 1)
        slope = (i % FG_SLOPE) / (FG_SLOPE - 1) * 2 - 1
        k = 1 + abs(slope) * 3
        for g in range(1, 4):
            d.line([(w * g / 4 * S, 0), (w * g / 4 * S, h * S)], fill=hexc("#1E2228"), width=S)
        pts = []
        for s in range(121):
            t = s / 120
            if rise > 0 and t <= rise:
                u = t / rise
            else:
                u = 1 - (t - rise) / max(1e-6, 1 - rise)
            u = min(1, max(0, u))
            v = u ** k if slope >= 0 else 1 - (1 - u) ** k
            pts.append((t * w * S, (h - v * h) * S))
        fill = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(fill).polygon(pts + [(w * S, h * S), (0, h * S)], fill=hexc(col, 26))
        img.alpha_composite(fill)
        ImageDraw.Draw(img).line(pts, fill=hexc(col), width=int(2.2 * S), joint="curve")
    return strip(fr, FG_RISE * FG_SLOPE, w, h)


def bar_strip(w, h, col, frames, alpha=0.85, cap=False):
    def fr(i, img):
        d = ImageDraw.Draw(img)
        v = i / (frames - 1)
        if v <= 0:
            return
        top = h * (1 - v)
        d.rectangle([0, top * S, w * S, h * S], fill=hexc(col, int(alpha * 255)))
        if cap:
            d.rectangle([0, top * S, w * S, (top + 2) * S], fill=hexc("#FFF3C4"))
    return strip(fr, frames, w, h)


NOTE_N = 86        # 0 past Length, 1 rest, 2.. MIDI 24-107 (writeDisplays)
SEQ_COLS = ["#FF6FB5", "#FF8FB1", "#F5C542", "#5AB0FF"]
FG_COLS = ["#FF7A59", "#F5C542", "#4ADE9B", "#5AB0FF"]
SEQ_NAMES = ["SEQ 1", "SEQ 2 · +C1", "SEQ 3 · +C2", "SEQ 4"]
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def cell_strip(w, h, col):
    def fr(i, img):
        d = ImageDraw.Draw(img)
        if i == 0:
            rr(d, (0, 0, w, h), 4, fill=hexc("#15181C"))
        elif i == 1:
            rr(d, (0, 0, w, h), 4, fill=hexc("#1E2228"))
        else:
            n = 24 + i - 2
            rr(d, (0, 0, w, h), 4, fill=hexc(col, 225))
            text(d, (w / 2, h / 2), "%s%d" % (NOTE_NAMES[n % 12], n // 12 - 1), F("Bold", 11), hexc(DARK), "mm")
    return strip(fr, NOTE_N, w, h)


def playhead_strip(cw, n, h):
    def fr(i, img):
        if i == 0:
            return
        d = ImageDraw.Draw(img)
        x = (i - 1) * cw
        rr(d, (x + 1, 0, x + cw - 1, h), 6, outline=hexc(CREAM, 200), width=1.5)
    return strip(fr, n + 1, cw * n, h)


def lane_ring_strip(w, h, idx, col):
    def fr(i, img):
        if i == idx:
            rr(ImageDraw.Draw(img), (0.75, 0.75, w - 0.75, h - 0.75), 8, outline=hexc(col), width=1.5)
    return strip(fr, 8, w, h)


# ============================================================ backgrounds
def load_page(name):
    img = Image.open(os.path.join(HERE, "pages", name + ".png")).convert("RGBA")
    img = img.crop((0, OFF * 2, 2560, 1280 - OFF * 2))
    return img.resize((W, H), Image.LANCZOS)


FRAMES = {"cosc1": (294, 442), "cosc2": (318, 506), "fltr": (418, 606), "echo": (318, 506),
          "signs": (371, 559), "repeat": (306, 450)}   # the mock-up's static Q-Link frame (640 coords)


def erase_frame(img, y0, y1, x0=22, x1=1257):
    """The MPC draws its own Q-Link frame, so the one painted into the mock-up goes."""
    y0 -= OFF
    y1 -= OFF
    px = img.load()

    def bright(p):
        return min(p[:3]) > 120

    for y in list(range(y0 - 1, y0 + 3)) + list(range(y1 - 1, y1 + 3)):
        src_y = y0 - 4 if y < y0 + 5 else y1 + 6
        row = y0 if y < y0 + 5 else y1
        for x in range(x0, x1 + 1):
            # the line is 2 px thin; a letter of the bank's label is taller
            line = bright(px[x, row]) or bright(px[x, row + 1])
            if line and not bright(px[x, row - 3]) and not bright(px[x, row + 4]):
                px[x, y] = px[x, src_y]
    for x in list(range(x0 - 1, x0 + 3)) + list(range(x1 - 2, x1 + 2)):
        src_x = x0 - 5 if x < 640 else x1 + 5
        for y in range(y0 - 1, y1 + 3):
            px[x, y] = px[min(W - 1, max(0, src_x)), y]
    # rounded corners
    for cx, cy in ((x0, y0), (x1 - 16, y0), (x0, y1 - 16), (x1 - 16, y1 - 16)):
        for y in range(cy - 2, cy + 19):
            for x in range(cx - 2, cx + 19):
                if 0 <= x < W and 0 <= y < H and bright(px[x, y]):
                    ref = px[x, cy - 6 if cy == y0 else min(H - 1, y1 + 8)]
                    px[x, y] = ref


def bank1(name):
    """The first bank's Q-Link frame: the mock-up's, its top moved under the bank's label."""
    y0, y1 = FRAMES[name]
    return (22, y0 - OFF + 5, 1236, y1 + 2 - y0 - 5)


def draw_card(d, x, y, w, h, q, title, sub, col):
    rr(d, (x, y, x + w, y + h), 10, fill=hexc(CARD_FILL), outline=hexc(CARD_LINE), width=1)
    rr(d, (x + 15, y + 1, x + 59, y + 4), 1.5, fill=hexc(col))
    text(d, (x + 12, y + 17), q, F("Bold", 12), hexc(col), "lm")
    text(d, (x + 33, y + 17), title, F("SemiBold", 14), hexc(CREAM), "lm", 2.0)
    if sub:
        text(d, (x + w - 14, y + 16), sub, F("Regular", 10), hexc(FAINT), "rm", 1.6)


CARD_X = [30, 338, 645, 953]
CARD_W, CARD_H = 297, 132
CARD_ROWS = [314 - OFF, 470 - OFF]


def card_controls(skin, comps, row_y, names, col, bip=(), stepped=()):
    """A row of Q-Link cards: knob in the middle, value under it."""
    for i, name in enumerate(names):
        x = CARD_X[i]
        size = 64
        kx, ky = x + CARD_W / 2 - size / 2, row_y + 34
        file = "knob_%d_%s_%d%d.png" % (size, col.strip("#"), name in bip, name in stepped)
        comps.append(knob(skin, file, knob_strip(size, col, name in bip, name in stepped), kx, ky, name))
        comps.append(value_label(skin, x + 8, row_y + 102, CARD_W - 16, 20, name, 15))


def page_dots(img, title_end_x, n, cur, hint):
    d = ImageDraw.Draw(img)
    y = 36 - OFF
    for k in range(n):
        cx = title_end_x + 18 + k * 14
        r = 3.5
        d.ellipse([(cx - r) * S, (y - r) * S, (cx + r) * S, (y + r) * S],
                  fill=hexc(CREAM if k == cur else "#3A3F47"))
    text(d, (title_end_x + 18 + n * 14 + 4, y), hint, F("SemiBold", 9), hexc(FAINT), "lm", 1.4)


def title_end(img):
    """Right end of the page title (the white caps after the logo) on the 1x background."""
    px = img.load()
    end = 380
    for x in range(370, 900):
        for y in range(28 - OFF, 46 - OFF):
            if min(px[x, y][:3]) > 180:
                end = x
                break
    return end


def with_dots(bg, n, cur, hint):
    """Draw the sub-page dots at 2x over a 1x background."""
    end = title_end(bg)
    big = bg.resize((W * S, H * S), Image.LANCZOS)
    page_dots(big, end, n, cur, hint)
    return finish(big)


# ============================================================ pages from the layout
def layout_controls(skin, els, page, comps, skip=lambda e: False):
    seen_float_chips = set()
    for e in els:
        if e["page"] != page or skip(e):
            continue
        t, name = e["type"], e["param"]
        if name and not name.startswith("@") and name not in PIDX:
            raise SystemExit("build_skin: no parameter named %r" % name)
        if t == 0 and not name.startswith("@"):
            size = int(round(e["w"]))
            bip, step = e["flags"] & 1, e["flags"] & 2
            file = "knob_%d_%s_%d%d.png" % (size, e["col"].strip("#"), bip, step)
            comps.append(knob(skin, file, knob_strip(size, e["col"], bip, step), e["x"], e["y"], name))
        elif t == 1 and not name.startswith("@"):
            comps.append(value_label(skin, e["x"], e["y"], e["w"], e["h"], name, e["fs"] or 15,
                                     e["col"], bool(e["center"])))
        elif t == 2 and not name.startswith("@") and n_choices(name) is None and e["value"] != -1:
            # a float with preset buttons (Drift): one small knob in their place instead
            if name not in seen_float_chips:
                seen_float_chips.add(name)
                size = 36
                file = "knob_%d_%s_00.png" % (size, "ECE8E0")
                comps.append(knob(skin, file, knob_strip(size, CREAM, 0, 0), e["x"] + 30, e["y"] - 1, name))
                comps.append(value_label(skin, e["x"] + 72, e["y"], 110, 34, name, 15, CREAM, False))
        elif t == 2 and not name.startswith("@"):
            w, h = int(round(e["w"])), int(round(e["h"]))
            base = "chip_%dx%d_%s_%s" % (w, h, re.sub(r"[^A-Za-z0-9]", "", e["label"]), e["col"].strip("#"))
            on_img, off_img = chip(w, h, e["label"], True, e["col"]), chip(w, h, e["label"], False, e["col"])
            if e["value"] == -1:
                comps.append(toggle(skin, base + "_on.png", on_img, base + "_off.png", off_img, e["x"], e["y"], name))
            else:
                comps.append(button(skin, base + "_on.png", on_img, base + "_off.png", off_img, e["value"],
                                    n_choices(name), e["x"], e["y"], name))
        elif t == 3:
            w, h = int(round(e["w"])), int(round(e["h"]))
            comps.append(select_box(skin, "dest_%dx%d.png" % (w, h), dest_box(w, h), e["x"], e["y"], name,
                                    (14, 0, w - 50, h), e["fs"] or 16))
        elif t == 4:
            w, h = int(round(e["w"])), int(round(e["h"]))
            file = "meter_%dx%d_%s.png" % (w, h, e["col"].strip("#"))
            comps.append(view(skin, file, bar_strip(w, h, e["col"], 21), 21, e["x"], e["y"], name))


# ============================================================ COSC (1.1.4): Eurorack-style modules
OSA_C, OSB_C, FOLD_C, SUB_C, ENVF_C = "#FF7A59", "#5AB0FF", "#C9A0FF", "#7FD6A4", "#FFC56B"
MOD_Y = 62                  # top of the module panels (628 coords)
MOD_H = 556


def page_canvas(title, hint, n_dots, cur):
    """A 2x page: the app's dark gradient, the FRIENDS header, the sub-page dots."""
    img = Image.new("RGBA", (W * S, H * S), hexc(BG))
    top = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    td = ImageDraw.Draw(top)
    for k in range(0, H * S, 4):                       # soft light from the top, as in the mock-up
        a = max(0, int(40 * (1 - k / (H * S * 0.6))))
        td.rectangle([0, k, W * S, k + 4], fill=(22, 26, 32, a))
    img.alpha_composite(top)
    d = ImageDraw.Draw(img)
    text(d, (22, 30), "FRIENDS", F("Bold", 28), hexc(CREAM), "ls", 5.0)
    # ModConcepts' header logo, the same art as Mates (brand/modconcepts-header-2x.png in the Mates repo)
    logo = Image.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "modconcepts-header-2x.png")).convert("RGBA")
    if S != 2:
        logo = logo.resize((logo.width * S // 2, logo.height * S // 2), Image.LANCZOS)
    img.alpha_composite(logo, (int(176 * S), int(11 * S)))
    d = ImageDraw.Draw(img)
    x = 372
    for k in range(n_dots):
        cx, cy, r = x + k * 13, 25, 3.5
        if k == cur:
            d.ellipse([(cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S], fill=hexc(CREAM))
        else:
            d.ellipse([(cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S], outline=hexc(CREAM), width=int(1.5 * S))
    return img, d


def screw(d, x, y):
    d.ellipse([(x - 7) * S, (y - 7) * S, (x + 7) * S, (y + 7) * S], fill=hexc("#2B2F36"), outline=hexc("#0A0B0D"), width=S)
    d.ellipse([(x - 5.2) * S, (y - 5.2) * S, (x + 5.2) * S, (y + 5.2) * S], fill=hexc("#5A606A"), outline=hexc("#7A818C", 150), width=S)
    d.line([((x - 3.8) * S, (y - 1.3) * S), ((x + 3.8) * S, (y + 1.3) * S)], fill=hexc("#1E2126"), width=int(1.8 * S))


def module_panel(img, x, w, title, sub, col):
    """A vertical module: brushed panel, colour stripe, four screws, name, maker."""
    y, h = MOD_Y, MOD_H
    grad = Image.new("RGBA", (int(w * S), int(h * S)), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    c0, c1 = hexc("#1D2026"), hexc("#15171B")
    for k in range(int(h * S)):
        t = k / (h * S)
        gd.line([(0, k), (w * S, k)], fill=tuple(int(c0[i] + (c1[i] - c0[i]) * t) for i in range(3)) + (255,))
    mask = Image.new("L", grad.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=6 * S, fill=255)
    img.paste(grad, (int(x * S), int(y * S)), mask)
    d = ImageDraw.Draw(img)
    rr(d, (x, y, x + w, y + h), 6, outline=hexc("#2F333A"), width=1)
    rr(d, (x, y, x + w, y + 4), 2, fill=hexc(col))
    for sx, sy in ((x + 16, y + 20), (x + w - 16, y + 20), (x + 16, y + h - 18), (x + w - 16, y + h - 18)):
        screw(d, sx, sy)
    text(d, (x + w / 2, y + 30), title, F("Bold", 20), hexc(CREAM), "ms", 4.0)
    if sub:
        text(d, (x + w / 2, y + 47), sub, F("SemiBold", 10), hexc(col), "ms", 2.5)
    text(d, (x + w / 2, y + h - 14), "MODCONCEPTS", F("SemiBold", 9), hexc("#5C626B"), "ms", 3.0)
    return d


def flt_panel(img, x, w, title, c0, c1):
    """1.3.5: a coloured-face module (brushed silver for SEM, yellow enamel for WASP)."""
    y, h = MOD_Y, MOD_H
    grad = Image.new("RGBA", (int(w * S), int(h * S)), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    a, b = hexc(c0), hexc(c1)
    rnd = random.Random(7)
    for k in range(int(h * S)):
        t = k / (h * S)
        base = [a[i] + (b[i] - a[i]) * t for i in range(3)]
        j = rnd.uniform(-5, 5) if title == "SEM" else rnd.uniform(-1.5, 1.5)   # brushed grain
        gd.line([(0, k), (w * S, k)], fill=tuple(max(0, min(255, int(c + j))) for c in base) + (255,))
    mask = Image.new("L", grad.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=6 * S, fill=255)
    img.paste(grad, (int(x * S), int(y * S)), mask)
    d = ImageDraw.Draw(img)
    rr(d, (x, y, x + w, y + h), 6, outline=hexc("#0A0B0D"), width=1.5)
    rr(d, (x + 1.5, y + 1.5, x + w - 1.5, y + h - 1.5), 5, outline=hexc("#FFFFFF", 70), width=1)
    for sx, sy in ((x + 16, y + 20), (x + w - 16, y + 20), (x + 16, y + h - 18), (x + w - 16, y + h - 18)):
        screw(d, sx, sy)
    text(d, (x + w / 2, y + 40), title, F("Bold", 22), hexc("#16181C"), "ms", 5.0)
    text(d, (x + w / 2, y + h - 14), "MODCONCEPTS", F("SemiBold", 9), hexc("#16181C", 150), "ms", 3.0)


def mlabel(d, x, y, s, size=12, col=FAINT, anchor="ms", sp=1.5, style="SemiBold"):
    text(d, (x, y), s, F(style, size), hexc(col), anchor, sp)


def qbadge(d, x, y, bank, n, col):
    rr(d, (x - 15, y - 8, x + 15, y + 8), 8, fill=hexc(DISP), outline=hexc(col), width=1)
    text(d, (x, y), "Q%d·%d" % (bank, n), F("Bold", 10), hexc(col), "mm")


def knob_ticks(d, cx, cy, r, n=11, pm=False, col="#5C626B"):
    for i in range(n):
        t = math.radians(-135 + 270 * i / (n - 1))
        x0, y0 = cx + (r + 3) * math.sin(t), cy - (r + 3) * math.cos(t)
        x1, y1 = cx + (r + 7) * math.sin(t), cy - (r + 7) * math.cos(t)
        d.line([(x0 * S, y0 * S), (x1 * S, y1 * S)], fill=hexc(col), width=int(1.2 * S))
    if pm:
        mlabel(d, cx - r - 8, cy + r + 4, "−", 14, "#5C626B", "mm", 0)
        mlabel(d, cx + r + 8, cy + r + 4, "+", 14, "#5C626B", "mm", 0)


def octave_strip(size, col, frames=5):
    """A big rotary switch with a pointer bar: one frame per octave, −2 to +2."""
    def fr(i, img):
        d = ImageDraw.Draw(img)
        c = size / 2
        r = c - 3
        d.ellipse([(c - r) * S, (c - r + 3) * S, (c + r) * S, (c + r + 3) * S], fill=hexc("#08090B"))
        d.ellipse([(c - r) * S, (c - r) * S, (c + r) * S, (c + r) * S], fill=hexc("#1F2329"), outline=hexc("#3A3F47"), width=S)
        for k in range(24):
            t = math.radians(k * 15)
            d.line([((c + (r - 1) * math.sin(t)) * S, (c - (r - 1) * math.cos(t)) * S),
                    ((c + (r - 5) * math.sin(t)) * S, (c - (r - 5) * math.cos(t)) * S)], fill=hexc("#2F343C"), width=2 * S)
        a = math.radians(-120 + 240 * i / (frames - 1))
        bar = Image.new("RGBA", img.size, (0, 0, 0, 0))
        bd = ImageDraw.Draw(bar)
        bd.rounded_rectangle([(c - 8) * S, (c - r + 6) * S, (c + 8) * S, (c + r - 6) * S], radius=8 * S,
                             fill=hexc("#353A43"), outline=hexc("#4A505A"), width=S)
        bd.line([(c * S, (c - r + 12) * S), (c * S, (c - 6) * S)], fill=hexc(col), width=int(3.5 * S))
        bar = bar.rotate(-math.degrees(a), resample=Image.BICUBIC, center=(c * S, c * S))
        img.alpha_composite(bar)
    return strip(fr, frames, size, size)


def octave_marks(d, cx, cy, r, col):
    for i, l in enumerate(["−2", "−1", "0", "+1", "+2"]):
        t = math.radians(-120 + 240 * i / 4)
        dx, dy = cx + (r + 8) * math.sin(t), cy - (r + 8) * math.cos(t)
        d.ellipse([(dx - 2.4) * S, (dy - 2.4) * S, (dx + 2.4) * S, (dy + 2.4) * S], fill=hexc("#5C626B"))
        lx, ly = cx + (r + 22) * math.sin(t), cy - (r + 22) * math.cos(t)
        text(d, (lx, ly), l, F("SemiBold", 13), hexc(DIM), "mm")


def fader_strip(w, h, col, frames=33, top=14, bot=14):
    """A fader cap riding a slot, with the level below it lit in the channel colour."""
    def fr(i, img):
        d = ImageDraw.Draw(img)
        v = i / (frames - 1)
        cx = w / 2
        y0, y1 = top, h - bot
        ky = y1 - (y1 - y0) * v
        if ky < y1:
            d.rectangle([(cx - 2) * S, ky * S, (cx + 2) * S, y1 * S], fill=hexc(col))
        rr(d, (cx - 22, ky - 11, cx + 22, ky + 15), 4, fill=hexc(DISP, 150))
        rr(d, (cx - 22, ky - 13, cx + 22, ky + 13), 4, fill=hexc("#353A43"), outline=hexc("#4A505A"), width=1)
        d.line([((cx - 16) * S, ky * S), ((cx + 16) * S, ky * S)], fill=hexc(col), width=3 * S)
    return strip(fr, frames, w, h)


def fader(skin, x, y, w, h, col, param):
    file = "fader_%dx%d_%s.png" % (w, h, col.strip("#"))
    img = fader_strip(w, h, col)
    skin.image(file, img)
    key = skin.define("fd_" + file, [focus_child(w, h), strip_child(file, 33, w, h)], actions=KNOB_ACTIONS)
    return custom(key, param, x, y, w, h, P(param), focus="Yes")


def chips(skin, comps, param, labels, x, y, w, h, col, gap=6, values=None, ring=None):
    n = len(labels)
    bw = (w - gap * (n - 1)) / n
    for i, lab in enumerate(labels):
        bx = x + i * (bw + gap)
        iw = int(round(bw))
        base = "chip_%dx%d_%s_%s%s" % (iw, h, re.sub(r"[^A-Za-z0-9]", "", lab) or "X%d" % i, col.strip("#"),
                                       "_r" if ring else "")
        comps.append(button(skin, base + "_on.png", chip(iw, h, lab, True, col, ring=ring), base + "_off.png",
                            chip(iw, h, lab, False, col), values[i] if values else i, n_choices(param), bx, y, param))


def mknob(skin, comps, d, cx, cy, r, col, param, bip=True, ticks=11, pm=False, tick_col="#5C626B"):
    size = int(2 * r + 12)
    knob_ticks(d, cx, cy, r + 6, ticks, pm, tick_col)
    file = "knob_%d_%s_%d0.png" % (size, col.strip("#"), int(bip))
    comps.append(knob(skin, file, knob_strip(size, col, bip, False), cx - size / 2, cy - size / 2, param))


def osc_module(skin, comps, img, x, name, col, wave_p, oct_p, fm_p, fm_mode_p, third):
    w = 396
    d = module_panel(img, x, w, name, "", col)
    Y = MOD_Y
    # scope
    rr(d, (x + 20, Y + 62, x + w - 20, Y + 140), 8, fill=hexc(DISP), outline=hexc(LINE), width=1)
    for k in range(1, 6):
        gx = x + 20 + (w - 40) * k / 6
        d.line([(gx * S, (Y + 66) * S), (gx * S, (Y + 136) * S)], fill=hexc("#1B1E23"), width=S)
    d.line([((x + 24) * S, (Y + 101) * S), ((x + w - 24) * S, (Y + 101) * S)], fill=hexc("#1B1E23"), width=S)
    comps.append(view(skin, "scope_shape_%s.png" % name[-1], shape_scope_strip(w - 56, 66, col), SHAPE_FR,
                      x + 28, Y + 68, "View Shape " + name[-1], "shape scope " + name[-1]))
    # 1.2.2: laid out in Q-Link order. Row 1: OCTAVE, SHAPE. Row 2: SYNC (A) or FINE (B), FM.
    bank = 1 if name == "OSC A" else 2
    shp = "Shape " + name[-1]
    lx, rx = x + 110, x + 290
    # 1 · octave switch
    mlabel(d, lx, Y + 170, "OCTAVE")
    octave_marks(d, lx, Y + 250, 44, col)
    sz = 96
    file = "octave_%d_%s.png" % (sz, col.strip("#"))
    comps.append(knob(skin, file, octave_strip(sz, col), lx - sz / 2, Y + 250 - sz / 2, oct_p))
    qbadge(d, lx, Y + 336, bank, 1, col)
    # 2 · shape
    mlabel(d, rx, Y + 200, "SHAPE")
    mknob(skin, comps, d, rx, Y + 250, 30, col, shp, False, 11)
    mlabel(d, rx - 44, Y + 290, "SIN", 8, FAINT, "ms", 1.0)
    mlabel(d, rx + 44, Y + 290, "PW", 8, FAINT, "ms", 1.0)
    comps.append(value_label(skin, rx - 70, Y + 290, 140, 18, shp, 14, CREAM))
    qbadge(d, rx, Y + 318, bank, 2, col)
    d.line([((x + 20) * S, (Y + 350) * S), ((x + w - 20) * S, (Y + 350) * S)], fill=hexc("#22262C"), width=S)
    # 3 · sync (A) / fine (B)
    if third == "sync":
        # 1.3.7: sync moved to OSC B (B follows A); OSC A gets its TUNE knob here
        mlabel(d, lx, Y + 376, "TUNE")
        mknob(skin, comps, d, lx, Y + 410, 26, col, "Tune A", True, 9, True)
        comps.append(value_label(skin, lx - 60, Y + 444, 120, 18, "Tune A", 13, DIM))
        qbadge(d, lx, Y + 472, bank, 3, col)
    else:
        # FINE, or SWEEP while SYNC is on (Fine B becomes a 0..+24 st sweep of the follower)
        sync_h = P("Sync B")
        for v, t in enumerate(("FINE", "SWEEP")):
            ti = canvas(120, 20)
            text(ImageDraw.Draw(ti), (60, 15), t, F("SemiBold", 12), hexc(FAINT if v == 0 else col), "ms", 1.5)
            te = image_entry(skin.image("oscb_third_%d.png" % v, finish(ti)), lx - 60, Y + 361, 120, 20)
            te["bounds"]["additionalInvalidatingHandles"].append("IndexedEnabling/%d/2/%s" % (v, sync_h))
            comps.append(te)
        mknob(skin, comps, d, lx, Y + 410, 26, col, "Fine B", True, 9)
        comps.append(value_label(skin, lx - 60, Y + 444, 120, 18, "Fine B", 13, DIM))
        qbadge(d, lx, Y + 472, bank, 3, col)
        # SYNC A → B: touch only, a small latching chip left of the knob
        toggle_chip(skin, comps, "Sync B", "SYNC", x + 14, Y + 397, 54, 26, col)
    # 4 · FM
    fm_name = "FM  B → A" if name == "OSC A" else "FM  A → B"
    mlabel(d, rx, Y + 370, fm_name)
    mknob(skin, comps, d, rx, Y + 410, 30, col, fm_p, False, 9)
    comps.append(value_label(skin, rx - 60, Y + 448, 120, 18, fm_p, 13, DIM))
    qbadge(d, rx, Y + 476, bank, 4, col)
    # FM response: touch only
    mlabel(d, x + 166, Y + 519, "FM RESPONSE", 10, FAINT, "rs", 1.6)
    chips_v(skin, comps, fm_mode_p, [("LIN", 0), ("EXP", 2), ("TZ", 1)], x + 176, Y + 500, 196, 28, col)


def fold_module(skin, comps, img, x):
    w = 396
    d = module_panel(img, x, w, "WAVEFOLDER", "", FOLD_C)
    Y = MOD_Y
    rr(d, (x + 20, Y + 62, x + w - 20, Y + 180), 8, fill=hexc(DISP), outline=hexc(LINE), width=1)
    comps.append(view(skin, "scope_fold_mod.png", fold_strip(w - 56, 100, FOLD_C), FOLD_AMP * FOLD_SYM,
                      x + 28, Y + 71, "View Fold"))
    for i, (cx, cy, t, p, c) in enumerate([(110, 272, "A · B BLEND", "Fold Blend", CREAM), (286, 272, "SHAPE", "Fold Shape", FOLD_C),
                                           (110, 420, "FOLD", "Fold Gain", FOLD_C), (286, 420, "SYMMETRY", "Symmetry", FOLD_C)]):
        mlabel(d, x + cx, Y + cy - 50, t)
        mknob(skin, comps, d, x + cx, Y + cy, 30, c, p, p == "Symmetry", 11, p == "Symmetry")
        if p == "Fold Blend":
            mlabel(d, x + cx - 40, Y + cy + 30, "A", 10, OSA_C, "ms", 1.0, "Bold")
            mlabel(d, x + cx + 40, Y + cy + 30, "B", 10, OSB_C, "ms", 1.0, "Bold")
        if p == "Fold Shape":
            mlabel(d, x + cx - 40, Y + cy + 30, "RND", 8, FAINT, "ms", 1.0)
            mlabel(d, x + cx + 40, Y + cy + 30, "SHP", 8, FAINT, "ms", 1.0)
        comps.append(value_label(skin, x + cx - 60, Y + cy + 40, 120, 18, p, 13, DIM))
        qbadge(d, x + cx, Y + cy + 68, 3, i + 1, FOLD_C)


FLT_COL, ENV_COL = "#F2C14E", "#FF9F43"
RESP = (22, 68 - OFF, 852, 250 - OFF)     # the response panel, 1x
NBARS = 32


SIGNS_C, ECHO_C = "#3DD6C6", "#7FD3FF"


def led_strip(size, col, frames=17):
    """An LED that glows with the envelope: frame 0 dark, frame 16 full."""
    def fr(i, img):
        d = ImageDraw.Draw(img)
        t = i / (frames - 1)
        c = size / 2
        if t > 0:
            g = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(g).ellipse([0, 0, size * S - 1, size * S - 1], fill=hexc(col, int(90 * t)))
            img.alpha_composite(g)
            d = ImageDraw.Draw(img)
        r = size * 0.28
        base = hexc("#2A1A18")
        lit = hexc(col)
        fill = tuple(int(base[k] + (lit[k] - base[k]) * t) for k in range(3)) + (255,)
        d.ellipse([(c - r) * S, (c - r) * S, (c + r) * S, (c + r) * S], fill=fill, outline=hexc("#0B0C0E"), width=S)
    return strip(fr, frames, size, size)


def env_section(skin, comps, d, x, w, y, title, col, names, bank):
    mlabel(d, x + 20, y, title, 11, col, "ls", 2.0, "Bold")
    step = (w - 40) / 4
    for i, (lab, p) in enumerate(zip(("ATTACK", "DECAY", "SUSTAIN", "RELEASE"), names)):
        cx = x + 20 + step * (i + 0.5)
        mlabel(d, cx, y + 30, lab, 10)
        mknob(skin, comps, d, cx, y + 66, 22, col, p, False, 9)
        comps.append(value_label(skin, cx - 46, y + 96, 92, 18, p, 13, DIM))
        qbadge(d, cx, y + 124, bank, i + 1, col)


# ============================================================ 1.3.8 hardware look (user's black/gold VCO reference)
# Panels with gold rail slots instead of screws, chickenhead and knurled cream knobs, tick-ring knobs,
# toggle switches for stepped choices. OSC A / OSC B / OSC MIX black + gold, WAVEFOLDER purple + gold,
# ENVELOPES and the whole REPEATER page brushed silver.
GOLD = "#E9B949"
TH_BLACK = dict(c0="#1B1B1C", c1="#0C0C0D", edge="#2A2A2B", gold=GOLD, title="#F6F1E4", slot=GOLD, slot_fill="#08090A",
                tick="#E9E4D6", label="#F3EEE2", val="#F6F1E4", hi="#FFE3A0", brushed=False, glyph=GOLD, ink="#111111",
                grain=14, bevel=16)
TH_PURPLE = dict(TH_BLACK, c0="#3A1F5C", c1="#1C0F30", edge="#4E2F78", tick="#D9C9F0")
TH_SILVER = dict(c0="#E4E7EA", c1="#B3B8BE", edge="#7D838A", gold="#16181B", title="#16181B", slot="#16181B",
                 slot_fill="#9AA0A7", tick="#2A2D31", label="#16181B", val="#16181B", hi="#C8700F", brushed=True,
                 glyph="#16181B", ink="#E4E7EA", grain=10, bevel=110)
AMBER = "#D97F12"


def hw_panel(img, x, w, title, th, glyph=None, y=None, h=None):
    y = MOD_Y if y is None else y
    h = MOD_H if h is None else h
    # drop shadow
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([x * S, (y + 4) * S, (x + w) * S, (y + h + 4) * S], radius=9 * S, fill=(0, 0, 0, 170))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(5 * S)))
    gw, gh = int(w * S), int(h * S)
    grad = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    a, b = hexc(th["c0"]), hexc(th["c1"])
    rnd = random.Random(zlib.crc32(title.encode()) & 0xFFFF)
    for k in range(gh):
        t = k / gh
        base = [a[i] + (b[i] - a[i]) * t for i in range(3)]
        j = rnd.uniform(-6, 6) if th["brushed"] else 0
        gd.line([(0, k), (gw, k)], fill=tuple(max(0, min(255, int(c + j))) for c in base) + (255,))
    noise = Image.effect_noise((gw, gh), 64).point(lambda v: int(min(255, abs(v - 128) * th["grain"] / 64)))
    speck = Image.new("RGBA", (gw, gh), (255, 255, 255, 0))
    speck.putalpha(noise)
    grad.alpha_composite(speck)
    mask = Image.new("L", grad.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, gw - 1, gh - 1], radius=9 * S, fill=255)
    img.paste(grad, (int(x * S), int(y * S)), mask)
    d = ImageDraw.Draw(img)
    rr(d, (x, y, x + w, y + h), 9, outline=hexc(th["edge"]), width=1.2)
    rr(d, (x + 1.5, y + 1.5, x + w - 1.5, y + h - 1.5), 8, outline=hexc("#FFFFFF", th["bevel"]), width=1)
    for sx, sy in ((x + 16, y + 12), (x + w - 58, y + h - 26)):
        rr(d, (sx, sy, sx + 42, sy + 15), 7.5, fill=hexc(th["slot_fill"]), outline=hexc(th["slot"]), width=2.4)
    text(d, (x + w - 40, y + 30), title, F("Bold", 21), hexc(th["title"]), "rs", 1.5)
    if glyph:
        gx, gy = x + w - 22, y + 23
        d.ellipse([(gx - 9.5) * S, (gy - 9.5) * S, (gx + 9.5) * S, (gy + 9.5) * S], fill=hexc(th["glyph"]))
        glyph(d, gx, gy, th["ink"])
    return d


def _ln(d, pts, col, w):
    d.line([(px * S, py * S) for px, py in pts], fill=hexc(col), width=int(round(w * S)), joint="curve")


def g_wave(d, cx, cy, ink):
    _ln(d, [(cx - 6 + 12 * k / 20, cy - 3.5 * math.sin(2 * math.pi * k / 20)) for k in range(21)], ink, 2.0)


def g_fold(d, cx, cy, ink):
    _ln(d, [(cx - 6, cy + 3), (cx - 3, cy - 3), (cx, cy + 3), (cx + 3, cy - 3), (cx + 6, cy + 3)], ink, 1.8)


def g_bars(d, cx, cy, ink):
    for dx, hh in ((-4, 3.5), (0, 5.5), (4, 3.5)):
        d.rectangle([(cx + dx - 1.4) * S, (cy - hh + 1) * S, (cx + dx + 1.4) * S, (cy + 4) * S], fill=hexc(ink))


def g_env(d, cx, cy, ink):
    _ln(d, [(cx - 6, cy + 4), (cx - 3, cy - 4), (cx, cy), (cx + 3, cy), (cx + 6, cy + 4)], ink, 1.8)


def g_note(d, cx, cy, ink):
    d.ellipse([(cx - 4.6) * S, (cy + 0.6) * S, (cx + 0.6) * S, (cy + 5) * S], fill=hexc(ink))
    _ln(d, [(cx + 0.2, cy + 3), (cx + 0.2, cy - 6), (cx + 4, cy - 4)], ink, 1.7)


def _pt(cx, cy, r, a):
    return cx + r * math.sin(math.radians(a)), cy - r * math.cos(math.radians(a))


def hw_arc(d, cx, cy, r, a0, a1, col, w):
    """An arc from a0 to a1 (degrees, 0 = up, clockwise) with round ends."""
    if a1 < a0:
        a0, a1 = a1, a0
    if a1 - a0 < 0.5:
        return
    box = [(cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S]
    d.arc(box, a0 - 90, a1 - 90, fill=hexc(col), width=int(round(w * S)))
    for an in (a0, a1):
        ex, ey = _pt(cx, cy, r, an)
        d.ellipse([(ex - w / 2) * S, (ey - w / 2) * S, (ex + w / 2) * S, (ey + w / 2) * S], fill=hexc(col))


def radial_disc(img, cx, cy, r, c_in, c_out, off=(-0.25, -0.35)):
    d = ImageDraw.Draw(img)
    a, b = hexc(c_out), hexc(c_in)
    n = max(8, int(r * S))
    for k in range(n):
        t = k / n                    # 0 outside .. 1 centre
        rk = r * (1 - t)
        ox, oy = cx + off[0] * r * t, cy + off[1] * r * t
        col = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
        d.ellipse([(ox - rk) * S, (oy - rk) * S, (ox + rk) * S, (oy + rk) * S], fill=col)


def knob_shadow(img, cx, cy, r, dy=4, blur=4, alpha=190):
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([(cx - r) * S, (cy - r + dy) * S, (cx + r) * S, (cy + r + dy) * S], fill=(0, 0, 0, alpha))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur * S)))


def chicken_strip(r, frames, pointer="#F4EFE2"):
    size = int(2 * r + 6)

    def fr(i, img):
        c = size / 2
        a = -120 + 240 * i / max(1, frames - 1)
        d = ImageDraw.Draw(img)
        d.ellipse([(c - r) * S, (c - r) * S, (c + r) * S, (c + r) * S], fill=hexc("#000000"))
        radial_disc(img, c, c, r - 0.8, "#3A3D42", "#0B0C0D")
        d = ImageDraw.Draw(img)
        pts = []
        n = 7
        for k in range(n * 24 + 1):
            an = k / (n * 24) * 360
            rr_ = r * 0.74 + r * 0.07 * math.cos(math.radians(an * n))
            pts.append(tuple(v * S for v in _pt(c, c, rr_, an + a)))
        d.polygon(pts, fill=hexc("#17191C"), outline=hexc("#4A4E55"))
        hl = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(hl).ellipse([(c - r * 0.58) * S, (c - r * 0.52) * S, (c + r * 0.18) * S, (c - r * 0.2) * S],
                                   fill=(255, 255, 255, 20))
        img.alpha_composite(hl)
        d = ImageDraw.Draw(img)
        p0, p1 = _pt(c, c, r * 0.12, a), _pt(c, c, r * 0.64, a)
        _ln(d, [p0, p1], pointer, 6)
        for px, py in (p0, p1):
            d.ellipse([(px - 3) * S, (py - 3) * S, (px + 3) * S, (py + 3) * S], fill=hexc(pointer))
    return strip(fr, frames, size, size)


def dot_knob_strip(r, acc, bipolar, frames=61):
    size = int(2 * r + 10)

    def fr(i, img):
        c = size / 2
        v = i / (frames - 1)
        a = -135 + 270 * v
        d = ImageDraw.Draw(img)
        if acc:
            hw_arc(d, c, c, r + 2.6, 0 if bipolar else -135, a, acc, 2.6)
        d.ellipse([(c - r) * S, (c - r) * S, (c + r) * S, (c + r) * S], fill=hexc("#000000"))
        radial_disc(img, c, c, r - 1, "#34373C", "#08090A")
        d = ImageDraw.Draw(img)
        ri = r * 0.72
        d.ellipse([(c - ri) * S, (c - ri) * S, (c + ri) * S, (c + ri) * S], fill=hexc("#16181B"), outline=hexc("#3C4046"), width=S)
        p0, p1 = _pt(c, c, r * 0.15, a), _pt(c, c, r * 0.9, a)
        _ln(d, [p0, p1], "#F4EFE2", 3.4)
        for px, py in (p0, p1):
            d.ellipse([(px - 1.7) * S, (py - 1.7) * S, (px + 1.7) * S, (py + 1.7) * S], fill=hexc("#F4EFE2"))
    return strip(fr, frames, size, size)


def cream_knob_strip(r, edge="#D9D2C3", frames=61):
    size = int(2 * r + 12)

    def fr(i, img):
        c = size / 2
        a = -135 + 270 * i / (frames - 1)
        d = ImageDraw.Draw(img)
        n = 44
        pts = []
        for k in range(n):
            a0 = 360 * k / n
            a1 = a0 + 360 / n / 2
            pts += [_pt(c, c, r + 4, a0), _pt(c, c, r + 4, a1), _pt(c, c, r - 1, a1), _pt(c, c, r - 1, a0 + 360 / n)]
        d.polygon([(px * S, py * S) for px, py in pts], fill=hexc(edge), outline=hexc("#1A1A1A"))
        radial_disc(img, c, c, r - 2, "#FFFDF7", "#CFC7B6", (-0.24, -0.4))
        d = ImageDraw.Draw(img)
        p0, p1 = _pt(c, c, r * 0.1, a), _pt(c, c, r * 0.86, a)
        _ln(d, [p0, p1], "#151515", 4)
        for px, py in (p0, p1):
            d.ellipse([(px - 2) * S, (py - 2) * S, (px + 2) * S, (py + 2) * S], fill=hexc("#151515"))
    return strip(fr, frames, size, size)


def switch_img(img, c, ang):
    """A bat-handle toggle switch drawn at (c, c) on img, lever at angle ang."""
    radial_disc(img, c, c, 15, "#E9ECEF", "#3A3E44", (-0.2, -0.3))
    d = ImageDraw.Draw(img)
    hexp = [tuple(v * S for v in _pt(c, c, 11, k * 60 + 30)) for k in range(6)]
    d.polygon(hexp, fill=hexc("#B9BDC3"), outline=hexc("#2A2D31"))
    d.ellipse([(c - 6) * S, (c - 6) * S, (c + 6) * S, (c + 6) * S], fill=hexc("#1A1C1F"))
    tip = _pt(c, c, 24, ang)
    _ln(d, [(c, c), tip], "#2B2E33", 8)
    _ln(d, [(c, c), tip], "#D5D8DC", 5.5)
    d.ellipse([(tip[0] - 4.4) * S, (tip[1] - 4.4) * S, (tip[0] + 4.4) * S, (tip[1] + 4.4) * S], fill=hexc("#F2F3F4"),
              outline=hexc("#555A60"), width=S)


def switch_strip(angles, size=64):
    def fr(i, img):
        switch_img(img, size / 2, angles[i])
    return strip(fr, len(angles), size, size)


def hw_ticks(d, cx, cy, r, th, n=21, major=5):
    for i in range(n):
        a = -135 + 270 * i / (n - 1)
        big = i % major == 0
        p0, p1 = _pt(cx, cy, r + 6, a), _pt(cx, cy, r + (12 if big else 10), a)
        _ln(d, [p0, p1], th["gold"] if big else th["tick"], 2.4 if big else 1.8)


def hw_label(d, x, y, s, th, size=12, col=None, anchor="mm", sp=1.6, style="Bold"):
    text(d, (x, y), s, F(style, size), hexc(col or th["label"]), anchor, sp)


def gold_scale(d, cx, cy, r, labels, n, th):
    """Numbered arc segments round a stepped knob: labels = [(text, index)] of n positions (-120..120)."""
    angs = [-120 + 240 * idx / (n - 1) for _, idx in labels]
    for k, ((lab, idx), a) in enumerate(zip(labels, angs)):
        gaps = [abs(a - b) for j, b in enumerate(angs) if j != k]
        half = max(3.0, min(gaps) / 2 - 5)
        hw_arc(d, cx, cy, r, max(a - half, -132), min(a + half, 132), th["gold"], 5)
        lx, ly = _pt(cx, cy, r + 15, a)
        text(d, (lx, ly), lab, F("Bold", 13), hexc(th["gold"]), "mm")


def side_arcs(d, cx, cy, r, th, dots=(None, None)):
    for k, (a0, a1) in enumerate(((-122, -78), (78, 122))):
        hw_arc(d, cx, cy, r, a0, a1, th["gold"], 3)
        px, py = _pt(cx, cy, r, a0 if k == 0 else a1)
        col = dots[k] or th["gold"]
        d.ellipse([(px - 5) * S, (py - 5) * S, (px + 5) * S, (py + 5) * S], fill=hexc(col))


def group_box(d, x, y, w, h, th, alpha=230):
    rr(d, (x, y, x + w, y + h), 14, outline=hexc(th["gold"], alpha), width=2)


def emblem(d, cx, cy, col):
    for dx, dy in ((-6, 4), (6, 4), (0, -6)):
        d.ellipse([(cx + dx - 8.5) * S, (cy + dy - 8.5) * S, (cx + dx + 8.5) * S, (cy + dy + 8.5) * S],
                  outline=hexc(col), width=int(2.4 * S))
    d.ellipse([(cx - 2.6) * S, (cy - 2.6) * S, (cx + 2.6) * S, (cy + 2.6) * S], fill=hexc(col))


def wave_icon(d, x, y, kind, col):
    P_ = {"sin": [(x - 7 + 14 * k / 20, y - 4 * math.sin(2 * math.pi * k / 20)) for k in range(21)],
          "tri": [(x - 7, y + 3), (x - 2.5, y - 3), (x + 2.5, y + 3), (x + 7, y - 3)],
          "saw": [(x - 7, y + 4), (x, y - 4), (x, y + 4), (x + 7, y - 4), (x + 7, y + 4)],
          "sq": [(x - 7, y + 4), (x - 7, y - 4), (x, y - 4), (x, y + 4), (x + 7, y + 4), (x + 7, y - 4)]}
    _ln(d, P_[kind], col, 1.8)


def scope_box(d, x, y, w, h, th):
    rr(d, (x, y, x + w, y + h), 6, fill=hexc("#050607"), outline=hexc(th["gold"], 230), width=1.4)
    for k in range(1, 4):
        gx = x + w * k / 4
        d.line([(gx * S, (y + 4) * S), (gx * S, (y + h - 4) * S)], fill=hexc("#FFFFFF", 13), width=S)
    d.line([((x + 4) * S, (y + h / 2) * S), ((x + w - 4) * S, (y + h / 2) * S)], fill=hexc("#FFFFFF", 18), width=S)


# ---- components
def hw_knob(skin, comps, img, cx, cy, kind, r, param, th, acc=None, bip=False, frames=61, ticks=True, edge=None):
    """kind: 'dot' (black, tick ring), 'cream' (knurled), 'chicken' (stepped, frames = choices)."""
    if kind == "dot":
        knob_shadow(img, cx, cy, r, 3, 3, 170)
        if ticks:
            hw_ticks(ImageDraw.Draw(img), cx, cy, r, th)
        stripimg = dot_knob_strip(r, acc, bip, frames)
        file = "hwk_dot_%d_%s_%d.png" % (r, (acc or "none").strip("#"), int(bip))
    elif kind == "cream":
        knob_shadow(img, cx, cy, r + 4, 5, 5, 190)
        stripimg = cream_knob_strip(r, edge or "#D9D2C3", frames)
        file = "hwk_cream_%d_%s.png" % (r, (edge or "D9D2C3").strip("#"))
    else:
        knob_shadow(img, cx, cy, r, 5, 5, 200)
        stripimg = chicken_strip(r, frames)
        file = "hwk_chick_%d_%d.png" % (r, frames)
    size = stripimg.width
    comps.append(knob(skin, file, stripimg, cx - size / 2, cy - size / 2, param))


def text_btn_img(w, h, lab, col, size=10):
    img = canvas(w, h)
    text(ImageDraw.Draw(img), (w / 2, h / 2), lab, F("Bold", size), hexc(col), "mm", 0.8)
    return finish(img)


def hw_switch(skin, comps, img, cx, cy, param, items, angles, th, on_col=None, r_lab=36, offsets=None, lab_size=10):
    """A toggle switch showing a choice parameter, with a touch label for each position.
    items: [(label, value)] in the order of angles (one frame per value, values 0..n-1)."""
    n = n_choices(param)
    order = sorted(range(len(items)), key=lambda k: items[k][1])
    frames_ang = [angles[order[v]] for v in range(n)]
    file = "hwsw_%s_%s.png" % (re.sub(r"[^A-Za-z0-9]", "", param), "_".join(str(int(a)) for a in frames_ang))
    comps.append(view(skin, file, switch_strip(frames_ang), n, cx - 32, cy - 32, param, param + " switch"))
    for k, (lab, val) in enumerate(items):
        if offsets:
            lx, ly = cx + offsets[k][0], cy + offsets[k][1]
        else:
            lx, ly = _pt(cx, cy, r_lab, angles[k])
            ly -= 4
            lx += (-6 if angles[k] < -10 else 8 if angles[k] > 10 else 0)
        bw, bh = max(34, int(len(lab) * 8 + 10)), 18
        safe = re.sub(r"[^A-Za-z0-9]", "", lab) or "M%d" % k
        base = "hwlb_%dx%d_%s_%s" % (bw, bh, safe, (on_col or th["hi"]).strip("#"))
        offc = th["label"]
        comps.append(button(skin, base + "_on.png", text_btn_img(bw, bh, lab, on_col or th["hi"], lab_size),
                            base + "_off_%s.png" % offc.strip("#"), text_btn_img(bw, bh, lab, offc, lab_size),
                            val, n, lx - bw / 2, ly - bh / 2, param))


def switch_toggle(skin, comps, cx, cy, param, ang_on, ang_off):
    """A two-way switch for a bool parameter: the switch itself is the button."""
    def im(a):
        c = canvas(64, 64)
        switch_img(c, 32, a)
        return finish(c)
    comps.append(toggle(skin, "hwtg_%d_on.png" % ang_on, im(ang_on), "hwtg_%d_off.png" % ang_off, im(ang_off),
                        cx - 32, cy - 32, param))


def hw_value(skin, comps, cx, y, param, th, size=14, w=140, left=False):
    if left:
        comps.append(value_label(skin, cx, y - 9, w, 18, param, size, th["val"], False))
    else:
        comps.append(value_label(skin, cx - w / 2, y - 9, w, 18, param, size, th["val"]))


# ---- modules
def hw_osc(skin, comps, img, X, name, col, oct_p, fm_p, fm_mode_p, third):
    th, W_ = TH_BLACK, 396
    Y = MOD_Y
    d = hw_panel(img, X, W_, name, th, g_wave)
    bank = 1 if name == "OSC A" else 2
    shp = "Shape " + name[-1]
    scope_box(d, X + 20, Y + 44, W_ - 40, 80, th)
    comps.append(view(skin, "scope_shape_%s_hw.png" % name[-1], shape_scope_strip(W_ - 56, 66, col), SHAPE_FR,
                      X + 28, Y + 51, "View Shape " + name[-1], "shape scope " + name[-1]))
    # 1 · octave: chickenhead with a numbered gold arc
    ox, oy = X + 112, Y + 226
    gold_scale(d, ox, oy, 62, [("−2", 0), ("−1", 1), ("0", 2), ("+1", 3), ("+2", 4)], 5, th)
    hw_knob(skin, comps, img, ox, oy, "chicken", 46, oct_p, th, frames=5)
    d = ImageDraw.Draw(img)
    hw_label(d, ox, oy + 86, "OCT", th, 16)
    qbadge(d, ox, oy + 106, bank, 1, col)
    # 2 · shape, wave icons round it
    sx, sy = X + 296, Y + 220
    hw_knob(skin, comps, img, sx, sy, "dot", 30, shp, th, acc=col)
    d = ImageDraw.Draw(img)
    for k, a in (("sin", -125), ("tri", -60), ("saw", 10), ("sq", 70)):
        ix, iy = _pt(sx, sy, 58, a)
        wave_icon(d, ix, iy, k, th["gold"])
    hw_label(d, sx + 56, sy + 40, "PW", th, 10, th["gold"], sp=0.5)
    hw_label(d, sx, sy + 62, "SHAPE", th, 14)
    hw_value(skin, comps, sx, sy + 81, shp, th)
    qbadge(d, sx, sy + 100, bank, 2, col)
    d.line([((X + 24) * S, (Y + 352) * S), ((X + W_ - 24) * S, (Y + 352) * S)], fill=hexc(th["gold"], 90), width=S)
    # 3 · TUNE (A) / FINE-SWEEP (B): cream knurled
    if third == "tune":
        tx, ty = X + 112, Y + 408
        side_arcs(d, tx, ty, 56, th)
        hw_knob(skin, comps, img, tx, ty, "cream", 30, "Tune A", th)
        d = ImageDraw.Draw(img)
        hw_label(d, tx, ty + 50, "TUNE", th, 15)
        hw_value(skin, comps, tx, ty + 69, "Tune A", th)
    else:
        tx, ty = X + 128, Y + 408
        hw_knob(skin, comps, img, tx, ty, "cream", 30, "Fine B", th)
        d = ImageDraw.Draw(img)
        sync_h = P("Sync B")
        for v, t in enumerate(("FINE", "SWEEP")):
            ti = canvas(120, 22)
            text(ImageDraw.Draw(ti), (60, 11), t, F("Bold", 15), hexc(th["label"] if v == 0 else col), "mm", 1.6)
            te = image_entry(skin.image("oscb_third_hw_%d.png" % v, finish(ti)), tx - 60, ty + 39, 120, 22)
            te["bounds"]["additionalInvalidatingHandles"].append("IndexedEnabling/%d/2/%s" % (v, sync_h))
            comps.append(te)
        hw_value(skin, comps, tx, ty + 69, "Fine B", th)
        # SYNC: B follows A (touch only), an up/down switch left of the knob
        yx, yy = X + 40, Y + 412
        hw_label(d, yx, yy - 34, "SYNC", th, 11, th["gold"], sp=1.2)
        hw_label(d, yx, yy + 34, "FREE", th, 9, sp=1.0)
        switch_toggle(skin, comps, yx, yy, "Sync B", -20, 200)
    qbadge(d, tx, ty + 88, bank, 3, col)
    # 4 · FM amount
    fx, fy = X + 296, Y + 404
    hw_knob(skin, comps, img, fx, fy, "dot", 26, fm_p, th)
    d = ImageDraw.Draw(img)
    hw_label(d, fx, fy + 46, "FM  B → A" if name == "OSC A" else "FM  A → B", th, 13)
    hw_value(skin, comps, fx, fy + 65, fm_p, th)
    qbadge(d, fx, fy + 84, bank, 4, col)
    # FM response: 3-way switch LIN / TZ / EXP (values 0 / 1 / 2), touch only
    rx, ry = X + 196, Y + 526
    hw_label(d, X + 22, ry + 2, "FM RESPONSE", th, 11, th["gold"], "lm", 1.4)
    hw_switch(skin, comps, img, rx, ry, fm_mode_p, [("LIN", 0), ("TZ", 1), ("EXP", 2)], [-55, 0, 55], th)
    if name == "OSC A":
        # 1.4.1 VOICE: PARA (each oscillator its own note) or MONO (one note for all), touch only
        vx, vy = X + 362, Y + 470
        hw_switch(skin, comps, img, vx, vy, "Play Mode", [("PARA", 0), ("MONO", 1)], [-20, 200], th,
                  offsets=[(0, -36), (0, 36)], lab_size=10)


def hw_fold(skin, comps, img, X):
    th, W_ = TH_PURPLE, 396
    Y = MOD_Y
    d = hw_panel(img, X, W_, "WAVEFOLDER", th, g_fold)
    scope_box(d, X + 20, Y + 44, W_ - 40, 80, th)
    comps.append(view(skin, "scope_fold_hw.png", fold_strip(W_ - 56, 68, FOLD_C), FOLD_AMP * FOLD_SYM,
                      X + 28, Y + 50, "View Fold"))
    cx, cy = X + W_ / 2, Y + 246
    side_arcs(d, cx, cy, 70, th)
    hw_knob(skin, comps, img, cx, cy, "cream", 44, "Fold Gain", th)
    d = ImageDraw.Draw(img)
    hw_label(d, cx, cy + 76, "FOLD", th, 18)
    hw_value(skin, comps, cx, cy + 97, "Fold Gain", th)
    qbadge(d, cx, cy + 116, 3, 1, FOLD_C)
    for ex_, t in ((X + 54, "WEST"), (X + W_ - 54, "COAST")):
        emblem(d, ex_, cy - 8, th["gold"])
        hw_label(d, ex_, cy + 22, t, th, 9, th["gold"], sp=2)
    group_box(d, X + 16, Y + 378, W_ - 32, 138, th)
    ky = Y + 420
    for k, (bx, p, lab, n, acc, bip) in enumerate(((X + 76, "Fold Blend", "BLEND", 2, None, False),
                                                   (X + W_ / 2, "Fold Shape", "SHAPE", 3, FOLD_C, False),
                                                   (X + W_ - 76, "Symmetry", "SYMMETRY", 4, None, True))):
        hw_knob(skin, comps, img, bx, ky, "dot", 25, p, th, acc=acc, bip=bip)
        d = ImageDraw.Draw(img)
        if p == "Fold Blend":
            hw_label(d, bx - 30, ky + 26, "A", th, 11, OSA_C, sp=0)
            hw_label(d, bx + 30, ky + 26, "B", th, 11, OSB_C, sp=0)
        elif p == "Fold Shape":
            hw_label(d, bx - 34, ky + 26, "RND", th, 9, th["gold"], sp=0.5)
            hw_label(d, bx + 34, ky + 26, "SHP", th, 9, th["gold"], sp=0.5)
        else:
            hw_label(d, bx - 30, ky + 26, "−", th, 13, th["gold"], sp=0)
            hw_label(d, bx + 30, ky + 26, "+", th, 13, th["gold"], sp=0)
        hw_label(d, bx, ky + 46, lab, th, 12)
        hw_value(skin, comps, bx, ky + 64, p, th, 14, 110)
        qbadge(d, bx, ky + 84, 3, n, FOLD_C)


def hw_fader_strip(w, h, col, frames=33, top=14, bot=14):
    def fr(i, img):
        d = ImageDraw.Draw(img)
        v = i / (frames - 1)
        cx = w / 2
        y0, y1 = top, h - bot
        ky = y1 - (y1 - y0) * v
        if ky < y1:
            rr(d, (cx - 2, ky, cx + 2, y1), 2, fill=hexc(col, 230))
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([(cx - 17) * S, (ky - 10) * S, (cx + 17) * S, (ky + 16) * S], radius=4 * S,
                                             fill=(0, 0, 0, 170))
        img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(2 * S)))
        d = ImageDraw.Draw(img)
        cap = Image.new("RGBA", img.size, (0, 0, 0, 0))
        cd = ImageDraw.Draw(cap)
        for k in range(int(26 * S)):
            t = k / (26 * S)
            a, b = hexc("#FFFAF0"), hexc("#BDB5A3")
            cd.line([((cx - 17) * S, (ky - 13) * S + k), ((cx + 17) * S, (ky - 13) * S + k)],
                    fill=tuple(int(a[j] + (b[j] - a[j]) * t) for j in range(3)) + (255,))
        m = Image.new("L", img.size, 0)
        ImageDraw.Draw(m).rounded_rectangle([(cx - 17) * S, (ky - 13) * S, (cx + 17) * S, (ky + 13) * S], radius=4 * S, fill=255)
        img.paste(cap, (0, 0), m)
        d = ImageDraw.Draw(img)
        rr(d, (cx - 17, ky - 13, cx + 17, ky + 13), 4, outline=hexc("#111111"), width=1)
        for k in (-7, 7):
            d.line([((cx - 13) * S, (ky + k) * S), ((cx + 13) * S, (ky + k) * S)], fill=hexc("#000000", 46), width=S)
        rr(d, (cx - 13, ky - 2, cx + 13, ky + 2), 2, fill=hexc(col))
    return strip(fr, frames, w, h)


def route_btn(w, h, on, col):
    """OSC MIX route button: lit FLT (through the filter) or dark BYPASS (straight to the VCA)."""
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    rr(d, (0.5, 0.5, w - 0.5, h - 0.5), 5, fill=hexc("#0B0C0E"), outline=hexc(col if on else "#3A3D42"), width=1.2)
    lx, ly = 11, h / 2
    if on:
        g = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(g).ellipse([(lx - 7) * S, (ly - 7) * S, (lx + 7) * S, (ly + 7) * S], fill=hexc(col, 90))
        img.alpha_composite(g)
        d = ImageDraw.Draw(img)
    d.ellipse([(lx - 3.5) * S, (ly - 3.5) * S, (lx + 3.5) * S, (ly + 3.5) * S], fill=hexc(col if on else "#2A2D31"))
    text(d, (lx + 9, h / 2), "FLT" if on else "BYPASS", F("Bold", 10 if on else 9), hexc(col if on else "#8A8D93"), "lm", 0.8)
    return finish(img)


def hw_mix(skin, comps, img, X):
    th, W_ = TH_BLACK, 340
    Y = MOD_Y
    d = hw_panel(img, X, W_, "OSC MIX", th, g_bars)
    top, bot = Y + 92, Y + 306
    for i, (lab, c, p) in enumerate((("A", OSA_C, "Mix A"), ("B", OSB_C, "Mix B"), ("FOLD", FOLD_C, "Mix Fold"),
                                     ("SUB", SUB_C, "Mix Sub"))):
        x = X + (52, 130, 210, 288)[i]
        hw_label(d, x, Y + 62, lab, th, 14, c)
        for k in range(11):
            yy = bot - (bot - top) * k / 10
            L = 9 if k % 5 == 0 else 5
            wdt = 2 if k % 5 == 0 else 1.4
            al = 255 if k % 5 == 0 else 180
            for s0, s1 in ((x - 16 - L, x - 16), (x + 16, x + 16 + L)):
                d.line([(s0 * S, yy * S), (s1 * S, yy * S)], fill=hexc(th["gold"], al), width=int(wdt * S))
        rr(d, (x - 4, top - 6, x + 4, bot + 6), 4, fill=hexc("#030304"), outline=hexc("#2D3035"), width=1)
        fh = int(bot - top + 28)
        file = "hwfader_%dx%d_%s.png" % (40, fh, c.strip("#"))
        fimg = hw_fader_strip(40, fh, c)
        skin.image(file, fimg)
        key = skin.define("fd_" + file, [focus_child(40, fh), strip_child(file, 33, 40, fh)], actions=KNOB_ACTIONS)
        comps.append(custom(key, p, x - 20, top - 14, 40, fh, P(p), focus="Yes"))
        hw_value(skin, comps, x, Y + 336, p, th, 14, 70)
        qbadge(d, x, Y + 355, 1, i + 1, c)
        # 1.4.1: FLT lit = through the filter; BYPASS = straight to the VCA (touch only)
        rp = "Flt Route " + ("A", "B", "Fold", "Sub")[i]
        comps.append(toggle(skin, "hwroute_%s_on.png" % c.strip("#"), route_btn(62, 26, True, c),
                            "hwroute_%s_off.png" % c.strip("#"), route_btn(62, 26, False, c), x - 31, Y + 370, rp))
    group_box(d, X + 16, Y + 404, W_ - 32, 112, th)
    t1, t2, ty = X + 96, X + 250, Y + 482
    hw_label(d, t1, Y + 426, "SUB FOLLOWS", th, 11)
    hw_switch(skin, comps, img, t1, ty, "Sub Source", [("OSC A", 0), ("OSC B", 1)], [-90, 90], th, SUB_C,
              offsets=[(-54, -6), (56, -6)], lab_size=11)
    hw_label(d, t2, Y + 426, "SUB OCT", th, 11)
    hw_switch(skin, comps, img, t2, ty, "Sub Octave", [("−1", 0), ("−2", 1)], [-90, 90], th, SUB_C,
              offsets=[(-44, -6), (44, -6)], lab_size=13)


def hw_envs(skin, comps, img, X, W_=400):
    th = TH_SILVER
    Y = MOD_Y
    d = hw_panel(img, X, W_, "ENVELOPES", th, g_env)
    d.line([((X + W_ / 2 + 5) * S, (Y + 50) * S), ((X + W_ / 2 + 5) * S, (Y + 400) * S)], fill=hexc("#16181B", 60), width=S)
    for c, (title, col, names, bank, led, badge_col) in enumerate((
            ("1 · FILTER", AMBER, ["Flt Attack", "Flt Decay", "Flt Sustain", "Flt Release"], 3, "View Env 1", ENVF_C),
            ("2 · VCA", "#16181B", ["Attack", "Decay", "Sustain", "Release"], 4, "View Env 2", CREAM))):
        cx = X + 110 + c * 190
        hw_label(d, cx + 8, Y + 62, title, th, 12, col, sp=1.4)
        comps.append(view(skin, "env_led_%d.png" % c, led_strip(16, ENVF_C if c == 0 else "#FF5A4E"), 17,
                          cx - 66, Y + 54, led, "env led %d" % c))
        for k, (lab, p) in enumerate(zip(("A", "D", "S", "R"), names)):
            ky = Y + 112 + k * 78
            hw_label(d, cx - 62, ky, lab, th, 20, col, sp=0)
            hw_knob(skin, comps, img, cx, ky, "dot", 22, p, th, acc=AMBER if c == 0 else "#2A2D31")
            d = ImageDraw.Draw(img)
            hw_value(skin, comps, cx + 40, ky, p, th, 14, 62, left=True)
            qbadge(d, cx, ky + 33, bank, k + 1, badge_col)
    group_box(d, X + 16, Y + 420, W_ - 32, 98, th, 200)
    for cx, lab, param, items in ((X + 110, "TIME RANGE", "Env Range", [("SHORT", 0), ("MED", 1), ("LONG", 2)]),
                                  (X + 300, "VCA MODE", "VCA", [("GATE", 0), ("PLUCK", 1), ("DRONE", 2)])):
        hw_label(d, cx, Y + 438, lab, th, 11, sp=1.4)
        hw_switch(skin, comps, img, cx, Y + 492, param, items, [-56, 0, 56], th, AMBER, r_lab=40)


def hw_row_knob(skin, comps, img, X, y, name, param, bank, n, col, th, acc=None, bip=False):
    kx = X + 44
    hw_knob(skin, comps, img, kx, y, "dot", 21, param, th, acc=acc, bip=bip)
    d = ImageDraw.Draw(img)
    tx = X + 86
    hw_label(d, tx, y - 17, name, th, 11, anchor="lm", sp=1.3)
    hw_value(skin, comps, tx, y + 2, param, th, 15, 106, left=True)
    qbadge(d, tx + 15, y + 22, bank, n, col)


def hw_seq_cell_strip(w, h, col):
    def fr(i, img):
        d = ImageDraw.Draw(img)
        if i == 0:
            rr(d, (0, 0, w, h), 4, fill=hexc("#0E1013"))
        elif i == 1:
            rr(d, (0, 0, w, h), 4, fill=hexc("#16181C"), outline=hexc("#24272C"), width=1)
        else:
            n = 24 + i - 2
            rr(d, (0, 0, w, h), 4, fill=hexc(col, 230))
            nm = NOTE_NAMES[n % 12]
            text(d, (w / 2, h / 2), "%s%d" % (nm, n // 12 - 1), F("Bold", 11), hexc("#111111"), "mm")
    return strip(fr, NOTE_N, w, h)


def scale_btn(w, h, lab, on):
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    for k in range(int(h * S)):
        t = k / (h * S)
        a, b = hexc("#2A2C30" if on else "#222428"), hexc("#0B0C0D")
        d.line([(0, k), (w * S, k)], fill=tuple(int(a[j] + (b[j] - a[j]) * t) for j in range(3)) + (255,))
    m = Image.new("L", img.size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=7 * S, fill=255)
    out = canvas(w, h)
    out.paste(img, (0, 0), m)
    d = ImageDraw.Draw(out)
    rr(d, (0.6, 0.6, w - 0.6, h - 0.6), 7, outline=hexc("#16181B" if on else "#3A3D42"), width=2 if on else 1.2)
    lx, ly = w / 2, 14
    if on:
        g = Image.new("RGBA", out.size, (0, 0, 0, 0))
        ImageDraw.Draw(g).ellipse([(lx - 9) * S, (ly - 9) * S, (lx + 9) * S, (ly + 9) * S], fill=hexc(OSB_C, 70))
        out.alpha_composite(g)
        d = ImageDraw.Draw(out)
    d.ellipse([(lx - 4) * S, (ly - 4) * S, (lx + 4) * S, (ly + 4) * S], fill=hexc(OSB_C if on else "#1B2433"),
              outline=hexc("#000000"), width=S)
    text(d, (w / 2, 32), lab, F("Bold", 11), hexc("#F6F1E4" if on else "#A9ACB2"), "mm", 1.0)
    return finish(out)


def footswitch_img(on):
    w, h = 150, 76
    img = canvas(w, h)
    fx, fy = 40, 38
    knob_shadow(img, fx, fy, 30, 3, 4, 180)
    radial_disc(img, fx, fy, 30, "#F4F5F6", "#3D4146", (-0.2, -0.3))
    d = ImageDraw.Draw(img)
    for k in range(36):
        p0, p1 = _pt(fx, fy, 27, k * 10), _pt(fx, fy, 22, k * 10)
        _ln(d, [p0, p1], "#555A60", 1)
    radial_disc(img, fx, fy, 18, "#FFFFFF", "#B9BDC3", (-0.2, -0.3))
    d = ImageDraw.Draw(img)
    col = "#4ADE80" if on else "#FF4D4D"
    lx, ly = 106, 22
    g = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(g).ellipse([(lx - 10) * S, (ly - 10) * S, (lx + 10) * S, (ly + 10) * S], fill=hexc(col, 90))
    img.alpha_composite(g)
    d = ImageDraw.Draw(img)
    d.ellipse([(lx - 5.5) * S, (ly - 5.5) * S, (lx + 5.5) * S, (ly + 5.5) * S], fill=hexc(col), outline=hexc("#000000"), width=S)
    text(d, (lx, 46), "ON" if on else "OFF", F("Bold", 13), hexc("#1E9E50" if on else "#D93A3A"), "mm", 1.0)
    return finish(img)


def hw_repeater_modules(skin, comps, img):
    th = TH_SILVER
    Y = MOD_Y
    PINK, YEL, BLUE = "#FF6FB5", "#F5C542", "#5AB0FF"
    # RHYTHM
    X, W_ = 22, 200
    d = hw_panel(img, X, W_, "RHYTHM", th, g_bars)
    py = Y + 122
    gold_scale(d, X + W_ / 2, py, 52, [("1", 0), ("8", 7), ("16", 15), ("24", 23), ("32", 31)], 32, th)
    hw_knob(skin, comps, img, X + W_ / 2, py, "chicken", 36, "Parent", th, frames=32)
    d = ImageDraw.Draw(img)
    hw_label(d, X + W_ / 2, py + 72, "PATTERN", th, 13)
    hw_value(skin, comps, X + W_ / 2, py + 91, "Parent", th, 14, 160)
    qbadge(d, X + W_ / 2, py + 110, 1, 1, PINK)
    d.line([((X + 20) * S, (Y + 258) * S), ((X + W_ - 20) * S, (Y + 258) * S)], fill=hexc(th["gold"], 70), width=S)
    # 1.4.1: CHILD A / B / C spawn companion rhythms for Seq 2 / 3 / 4 (CLOCK moved to the SEQUENCER)
    hw_row_knob(skin, comps, img, X, Y + 304, "CHILD A", "Child 1", 1, 2, SEQ_COLS[1], th, acc=SEQ_COLS[1])
    hw_row_knob(skin, comps, img, X, Y + 384, "CHILD B", "Child 2", 1, 3, SEQ_COLS[2], th, acc=SEQ_COLS[2])
    hw_row_knob(skin, comps, img, X, Y + 464, "CHILD C", "Child 3", 1, 4, SEQ_COLS[3], th, acc=SEQ_COLS[3])
    # MELODY
    X2 = 236
    d = hw_panel(img, X2, W_, "MELODY", th, g_note)
    gold_scale(d, X2 + W_ / 2, py, 52, [("1", 0), ("4", 3), ("8", 7), ("12", 11), ("16", 15)], 17, th)
    hw_knob(skin, comps, img, X2 + W_ / 2, py, "chicken", 36, "Length", th, frames=17)
    d = ImageDraw.Draw(img)
    hw_label(d, X2 + W_ / 2, py + 72, "LENGTH", th, 13)
    hw_value(skin, comps, X2 + W_ / 2, py + 91, "Length", th, 14, 160)
    qbadge(d, X2 + W_ / 2, py + 110, 2, 2, BLUE)
    d.line([((X2 + 20) * S, (Y + 258) * S), ((X2 + W_ - 20) * S, (Y + 258) * S)], fill=hexc(th["gold"], 70), width=S)
    hw_row_knob(skin, comps, img, X2, Y + 304, "SCALE", "Scale", 2, 1, BLUE, th, acc=BLUE)
    hw_row_knob(skin, comps, img, X2, Y + 384, "SPREAD", "Spread", 2, 3, BLUE, th, acc=BLUE)
    hw_row_knob(skin, comps, img, X2, Y + 464, "DOWN / UP", "Down/Up", 2, 4, BLUE, th, acc=BLUE, bip=True)
    # SEQUENCER
    X3, W3 = 450, 808
    d = hw_panel(img, X3, W3, "SEQUENCER", th, g_bars)
    dx, dy, dw, dh = X3 + 20, Y + 46, W3 - 40, 226
    rr(d, (dx, dy, dx + dw, dy + dh), 8, fill=hexc("#050607"), outline=hexc("#16181B"), width=1.6)
    gx = dx + 86
    cw = (dw - 100) / 16
    ch = 40
    for st in range(16):
        text(d, (gx + cw * st + cw / 2, dy + 16), str(st + 1), F("Bold", 9), hexc("#6B6E74"), "mm")
    for r in range(4):
        ry = dy + 28 + r * (ch + 8)
        nm, sub = (("SEQ 1", ""), ("SEQ 2", "CHILD A"), ("SEQ 3", "CHILD B"), ("SEQ 4", "CHILD C"))[r]
        text(d, (dx + 14, ry + ch / 2 - (6 if sub else 0)), nm, F("Bold", 12), hexc(SEQ_COLS[r]), "lm", 1.0)
        if sub:
            text(d, (dx + 14, ry + ch / 2 + 9), sub, F("Bold", 9), hexc("#8A8D93"), "lm", 1.0)
        cimg = hw_seq_cell_strip(int(cw - 4), ch, SEQ_COLS[r])
        for st in range(16):
            comps.append(view(skin, "hwcell_%d.png" % r, cimg, NOTE_N, gx + cw * st + 2, ry, "View Seq%d %d" % (r + 1, st + 1)))
    comps.append(view(skin, "hwplayhead.png", playhead_strip(cw, 16, 4 * (ch + 8)), 17, gx, dy + 24, "View Rep Pos"))
    hw_label(d, X3 + 24, Y + 300, "SCALE", th, 12, anchor="lm")
    names = ["OCTAVE", "MAJOR", "MINOR", "PENTA", "BLUES", "DORIAN", "CHROM"]
    bw = int((W3 - 48 - 6 * 8) / 7)
    for i, nm in enumerate(names):
        bx = X3 + 24 + i * (bw + 8)
        base = "hwscale_%d_%s" % (bw, nm)
        comps.append(button(skin, base + "_on.png", scale_btn(bw, 46, nm, True), base + "_off.png", scale_btn(bw, 46, nm, False),
                            i, 7, bx, Y + 318, "Scale"))
    group_box(d, X3 + 16, Y + 392, W3 - 32, 132, th, 200)
    # 1.4.1: always synced to the MPC; the CLOCK rotary (16ths x the divider) replaces the MPC / FREE switch
    hw_label(d, X3 + 44, Y + 438, "CLOCK", th, 12, anchor="lm")
    hw_label(d, X3 + 44, Y + 456, "MPC SYNC", th, 9, th["gold"], "lm", 1.2)
    hw_value(skin, comps, X3 + 44, Y + 486, "Rep Clock", th, 16, 100, left=True)
    ccx, ccy = X3 + 236, Y + 466
    gold_scale(d, ccx, ccy, 44, [("/8", 0), ("/4", 2), ("x1", 5), ("x4", 8)], 9, th)
    hw_knob(skin, comps, img, ccx, ccy, "chicken", 28, "Rep Clock", th, frames=9)
    d = ImageDraw.Draw(img)
    # 1.1.0 GATE: how long each note holds (5% of a step up to 4 steps)
    gx_, gy_ = X3 + W3 / 2 + 6, Y + 466
    hw_knob(skin, comps, img, gx_, gy_, "dot", 26, "Rep Gate", th, acc="#FF6FB5")
    d = ImageDraw.Draw(img)
    hw_label(d, gx_ + 44, gy_ - 12, "GATE", th, 12, anchor="lm")
    hw_value(skin, comps, gx_ + 44, gy_ + 12, "Rep Gate", th, 16, 90, left=True)
    fx = X3 + W3 - 150
    hw_label(d, fx + 30, Y + 414, "REPEATER", th, 12)
    comps.append(toggle(skin, "hwfoot_on.png", footswitch_img(True), "hwfoot_off.png", footswitch_img(False),
                        fx - 40, Y + 432, "Repeater On"))
    qbadge(d, ccx, ccy + 50, 3, 1, "#FF6FB5")
    qbadge(d, gx_ + 120, gy_ + 12, 3, 2, "#FF6FB5")
    return [(22, Y, 200, MOD_H), (236, Y, 200, MOD_H), (X3 + 16, Y + 392, W3 / 2 + 160, 132)]


def build_cosc(skin, els):
    img, d = page_canvas("COSC · OSC A · OSC B · WAVEFOLDER", "", 2, 0)
    comps = []
    hw_osc(skin, comps, img, 22, "OSC A", OSA_C, "Octave A", "FM B>A", "FM Mode", "tune")
    hw_osc(skin, comps, img, 22 + 420, "OSC B", OSB_C, "Octave B", "FM A>B", "FM Mode B", "fine")
    hw_fold(skin, comps, img, 22 + 840)
    bg = finish(img)
    comps.insert(0, image_entry(skin.image("bg_cosc1.png", bg.convert("RGB")), 0, 0, W, H))
    q = [(22, MOD_Y, 396, MOD_H), (442, MOD_Y, 396, MOD_H), (862, MOD_Y, 396, MOD_H)]
    tab(skin, "COSC", 0, comps, q, 0)


# ---- 1.1.0 EXPRESSION: COSC's second page. Press (aftertouch / MPE pressure) and Slide (CC74 / MPE slide)
# each play a destination; MPE SETTINGS opens the SDK's MPE page (mpe_ui.json), COSC's third page.
XPICK = "Local/3/xprPick"
XPICK_CLOSED = "IndexedEnabling/0/3/" + XPICK
PRESS_C, SLIDE_C = "#FF9F43", "#3DD6C6"
MPE_SUB, COSC_SUBS = 2, 3


def meter_strip(w, h, col, bip):
    def fr(i, img):
        v = i / 16
        d = ImageDraw.Draw(img)
        rr(d, (0, 0, w, h), h / 2, fill=hexc("#050607"), outline=hexc("#2A2D31"), width=1)
        a, b = (0.5, v) if bip else (0.0, v)
        a, b = min(a, b), max(a, b)
        if b - a > 0.004:
            rr(d, (3 + (w - 6) * a, 3, 3 + (w - 6) * b, h - 3), (h - 6) / 2, fill=hexc(col))
        if bip:
            d.line([(w / 2 * S, 2 * S), (w / 2 * S, (h - 2) * S)], fill=hexc("#FFFFFF", 90), width=S)
    return strip(fr, 17, w, h)


def mpe_lamp_strip(w, h):
    def fr(i, img):
        d = ImageDraw.Draw(img)
        on = i == 1
        rr(d, (0, 0, w, h), h / 2, fill=hexc("#1E5A2E" if on else "#050607"), outline=hexc("#2A2D31"), width=1)
        cx, cy = 22, h / 2
        if on:
            g = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(g).ellipse([(cx - 9) * S, (cy - 9) * S, (cx + 9) * S, (cy + 9) * S], fill=hexc("#5BFF8A", 200))
            img.alpha_composite(g.filter(ImageFilter.GaussianBlur(4 * S)))
        d.ellipse([(cx - 6) * S, (cy - 6) * S, (cx + 6) * S, (cy + 6) * S], fill=hexc("#5BFF8A" if on else "#2A2D31"))
        text(d, (cx + 18, cy), "MPE ON" if on else "MPE OFF", F("Bold", 15), hexc(CREAM if on else DIM), "lm", 2.0)
    return strip(fr, 2, w, h)


def settings_button(skin, x, y, w, h):
    """MPE SETTINGS: opens the SDK's MPE settings page (zone, channels, bend range), COSC's next page."""
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    rr(d, (0.5, 0.5, w - 0.5, h - 0.5), 10, fill=hexc("#22262C"), outline=hexc("#0A0B0D"), width=1.2)
    text(d, (w / 2, h / 2), "MPE SETTINGS  \u203a", F("SemiBold", 16), hexc(CREAM), "mm", 1.6)
    f = skin.image("xmpe_settings_%dx%d.png" % (w, h), finish(img))
    return entry("Button", "MPE settings", {"version": 2, "onImage": f, "offImage": f, "buttonId": MPE_SUB,
                                            "numButtonsInGroup": COSC_SUBS, "handleName": "Data",
                                            "gestureBehaviour": "Instant"}, x, y, w, h,
                 remap={"Data": "CurrentSubTab"})


def build_expr(skin, els):
    th = TH_SILVER
    img, d = page_canvas("", "", 2, 1)
    comps = []
    Y = MOD_Y
    w = 396
    for k, (title, src, dest, amt, meter, col, bip) in enumerate([
            ("PRESS", "AFTERTOUCH \u00b7 MPE PRESSURE", "Press To", "Press Amt", "View Press", PRESS_C, False),
            ("SLIDE", "CC74 \u00b7 MPE SLIDE", "Slide To", "Slide Amt", "View Slide", SLIDE_C, True)]):
        x = 22 + k * (w + 24)
        d = hw_panel(img, x, w, title, th, g_wave)
        hw_label(d, x + w / 2, Y + 58, src, th, 10, INK, "mm", 2.0, "Light")
        hw_label(d, x + 20, Y + 94, "TO", th, 10, INK, "ls", 2.0, "Light")
        qbadge(d, x + w - 34, Y + 89, 1, 2 * k + 1, col)
        comps += picker_opener(skin, k + 1, x + 18, Y + 104, w - 36, 64, dest, XPICK, 19)
        silver_knob(skin, comps, img, x + w / 2, Y + 278, 36, amt, col, 1, 2 * k + 2, "AMOUNT", True)
        d = ImageDraw.Draw(img)
        hw_label(d, x + 20, Y + 400, "NOW", th, 10, INK, "ls", 2.0, "Light")
        comps.append(view(skin, "xmeter_%s.png" % title.lower(), meter_strip(w - 40, 26, col, bip), 17, x + 20, Y + 410,
                          meter, meter + " meter"))
        hw_label(d, x + w / 2, Y + 470, "SAME ROUTING WITH OR WITHOUT MPE", th, 9, INK, "mm", 1.6, "Light")
    x = 22 + 2 * (w + 24)
    w3 = 1258 - x
    d = hw_panel(img, x, w3, "MPE", th, g_note)
    comps.append(view(skin, "xmpe_lamp.png", mpe_lamp_strip(w3 - 60, 44), 2, x + 30, Y + 70, "View MPE", "mpe lamp"))
    lines = ["MPE ON: each note bends, presses", "and slides on its own channel.", "",
             "MPE OFF: channel and poly aftertouch", "play PRESS, CC74 plays SLIDE.", "",
             "Zone, channels and bend range:"]
    for n, t in enumerate(lines):
        hw_label(d, x + 30, Y + 150 + n * 24, t, th, 12, INK, "lm", 0.6, "Light")
    comps.append(settings_button(skin, x + 30, Y + 330, w3 - 60, 64))
    # 1.1.0 MIDI OUT: the REPEATER, LFO and FGs out to other MPC tracks (and the CV jacks) through a port named Friends
    d.line([((x + 20) * S, (Y + 416) * S), ((x + w3 - 20) * S, (Y + 416) * S)], fill=hexc(INK, 60), width=S)
    hw_label(d, x + 30, Y + 446, "MIDI OUT", th, 13, INK, "lm", 2.0, "Bold")
    comps.append(toggle(skin, "midiout_on.png", chip(150, 48, "ON", True, "#5BFF8A"), "midiout_off.png",
                        chip(150, 48, "OFF", False, "#5BFF8A"), x + w3 - 180, Y + 422, "MIDI Out"))
    for n, t in enumerate(["SEQ 1-4: notes, channels 1-4", "LFO-8: CC 20-27 \u00b7 FG 1-4: CC 28-31 (ch 1)",
                           "On a track: MIDI input Friends, pick the channel"]):
        hw_label(d, x + 30, Y + 492 + n * 22, t, th, 11, INK, "lm", 0.5, "Light")
    comps.insert(0, image_entry(skin.image("bg_expr.png", finish(img).convert("RGB")), 0, 0, W, H))
    pk = dest_pickers(skin, [("PRESS TO", "Press To", PRESS_C), ("SLIDE TO", "Slide To", SLIDE_C)], XPICK)
    q = [(30, Y + 80, x - 54, 300)]
    tab(skin, "EXPRESSION", 0, comps, q, 1, closed=XPICK_CLOSED, pickers=pk)


def build_fltr(skin, els):
    """FLTRVCA: OSC MIX -> WASP -> ENVELOPES, three vertical modules."""
    img, d = page_canvas("FLTRVCA", "", 0, 0)
    comps = []
    Y = MOD_Y
    gap = 18
    # ---- OSC MIX (1.3.8 hardware look)
    mx, mw = 22, 340
    hw_mix(skin, comps, img, mx)
    # ---- FILTER: 1.3.5 one module per model, swapped by Filter Model (SEM = 0, Wasp = 1):
    # SEM is brushed silver, WASP is yellow enamel. Everything in it is drawn per model.
    # The param keeps its order {Wasp = 0, SEM = 1} so saved projects still load; the chips show SEM first.
    wx, ww = mx + mw + gap, 460
    for v, name, face0, face1, acc, ink, sub_ink in (
            (1, "SEM", "#CBD0D6", "#9EA4AC", "#E8EBEF", "#16181C", "#3A4049"),
            (0, "WASP", "#F4C63D", "#D9A514", FLT_COL, "#16181C", "#4A3A08")):
        fc = len(comps)
        lay = canvas(W, H)
        flt_panel(lay, wx, ww, name, face0, face1)
        d = ImageDraw.Draw(lay)
        rx0, ry0, rw, rh = wx + 16, Y + 62, ww - 32, 92
        rr(d, (rx0, ry0, rx0 + rw, ry0 + rh), 8, fill=hexc(DISP), outline=hexc("#0A0B0D"), width=1.5)
        zero = ry0 + 8 + (rh - 16) * 18 / 60
        d.line([((rx0 + 6) * S, zero * S), ((rx0 + rw - 6) * S, zero * S)], fill=hexc("#2E333B"), width=S)
        bw = (rw - 12) / NBARS
        disp_col = FLT_COL if name == "WASP" else "#D9DEE4"
        bar = bar_strip(max(2, int(bw - 2)), int(rh - 16), disp_col, 25, 0.55, cap=True)
        for b in range(NBARS):
            comps.append(view(skin, "flt_bar_mini_%d.png" % v, bar, 25, rx0 + 6 + b * bw + 1, ry0 + 8, "View Flt %d" % (b + 1),
                              "flt bar %d %d" % (v, b)))
        mlabel(d, wx + ww / 2, Y + 174, "CUTOFF", 12, sub_ink, "ms", 1.5, "Bold")
        mknob(skin, comps, d, wx + ww / 2, Y + 214, 30, acc, "Cutoff", False, 11, tick_col=sub_ink)
        comps.append(value_label(skin, wx + ww / 2 - 60, Y + 250, 120, 18, "Cutoff", 14, ink))
        qbadge(d, wx + ww / 2 + 72, Y + 214, 2, 1, acc)
        for k, (lab, p, n, bip) in enumerate((("RES", "Res", 2, False), ("NOTCH", "Notch", 3, False),
                                              ("FILTER DEPTH", "Flt Env Depth", 4, True))):
            cx = wx + 90 + k * 140
            mlabel(d, cx, Y + 296, lab, 10, sub_ink, "ms", 1.5, "Bold")
            mknob(skin, comps, d, cx, Y + 332, 24, acc if k < 2 else ENVF_C, p, bip, 9, tick_col=sub_ink)
            comps.append(value_label(skin, cx - 50, Y + 362, 100, 18, p, 13, ink))
            qbadge(d, cx, Y + 390, 2, n, acc if k < 2 else ENVF_C)
        d.line([((wx + 20) * S, (Y + 420) * S), ((wx + ww - 20) * S, (Y + 420) * S)], fill=hexc(sub_ink, 120), width=S)
        mlabel(d, wx + 20, Y + 452, "MODEL", 10, sub_ink, "ls", 1.8, "Bold")
        chips(skin, comps, "Filter Model", ["SEM", "WASP"], wx + 20, Y + 462, 124, 32, acc, values=[1, 0], ring="#16181C")
        mlabel(d, wx + 164, Y + 452, "MODE", 10, sub_ink, "ls", 1.8, "Bold")
        chips(skin, comps, "Flt Mode", ["LP", "BP"], wx + 164, Y + 462, 104, 32, acc, ring="#16181C")
        mlabel(d, wx + 288, Y + 452, "KEY TRACK", 10, sub_ink, "ls", 1.8, "Bold")
        chips(skin, comps, "Key Track", ["0%", "50%", "100%"], wx + 288, Y + 462, ww - 308, 32, acc, ring="#16181C")
        face = finish(lay).crop((wx, Y, wx + ww, Y + MOD_H))
        comps.insert(fc, image_entry(skin.image("flt_face_%d.png" % v, face), wx, Y, ww, MOD_H))
        for c in comps[fc:]:
            c["bounds"]["additionalInvalidatingHandles"].append("IndexedEnabling/%d/2/%s" % (v, P("Filter Model")))
    # ---- ENVELOPES (1.3.8: brushed silver, A-140-2 style columns)
    ex, ew = wx + ww + gap, 400
    hw_envs(skin, comps, img, ex, ew)
    bg = finish(img)
    comps.insert(0, image_entry(skin.image("bg_fltr.png", bg.convert("RGB")), 0, 0, W, H))
    q = [(mx, Y, mw, MOD_H), (wx, Y, ww, MOD_H), (ex + 12, Y + 48, ew / 2 - 12, 352), (ex + ew / 2 + 8, Y + 48, ew / 2 - 16, 352)]
    tab(skin, "FLTRVCA", 1, comps, q, 0)


FG_X = [22, 334, 645, 957]


# ============================================================ destination pickers (1.3.1, as Mates)
# A tap on a destination box opens a full-screen list of every destination, grouped by page.
# A UI-only value says which picker is open (0 closed, 1..n the slot); the destinations are
# buttons of that slot's Dest parameter, one per option, so the chosen one lights up.
LPICK = "Local/9/lanePick"          # SIGNS lanes 1-8
LPICK_CLOSED = "IndexedEnabling/0/9/" + LPICK
RPICK = "Local/5/routePick"         # FG routing slots 1-4 (FG page and ROUTE FG)
RPICK_CLOSED = "IndexedEnabling/0/5/" + RPICK
OPICK = "Local/5/outPick"           # REPEATER outputs A-D
OPICK_CLOSED = "IndexedEnabling/0/5/" + OPICK
ROUTE_SLOTS = [("ROUTE %d" % (k + 1), "Route %d Dest" % (k + 1), FG_COLS[k]) for k in range(4)]
OUT_SLOTS = [("OUT %s" % o, "Out %s Dest" % o, SEQ_COLS[k]) for k, o in enumerate("ABCD")]
PICK_GROUPS = [
    ("NOTES", "#FF6FB5", [("Note A", "NOTE A"), ("Note B", "NOTE B"), ("Note C", "NOTE C")]),
    ("OSC A", OSA_C, [("Pitch A", "PITCH"), ("Tune A", "TUNE"), ("Shape A", "SHAPE"), ("FM B>A", "FM B>A")]),
    ("OSC B", OSB_C, [("Pitch B", "PITCH"), ("Tune B", "TUNE"), ("Shape B", "SHAPE"), ("Fine B", "FINE"), ("FM A>B", "FM A>B")]),
    ("FOLDER", FOLD_C, [("Fold Blend", "BLEND"), ("Fold Shape", "SHAPE"), ("Fold Gain", "GAIN"), ("Symmetry", "SYMMETRY")]),
    ("MIX", CREAM, [("Mix A", "OSC A"), ("Mix B", "OSC B"), ("Mix Fold", "FOLD"), ("Mix Sub", "SUB")]),
    ("FILTER", FLT_COL, [("Cutoff", "CUTOFF"), ("Res", "RES"), ("Notch", "NOTCH"), ("Filter Depth", "DEPTH"),
                         ("Key Track", "KEY TRACK")]),
    ("ADSR 1", ENVF_C, [("Flt Attack", "ATTACK"), ("Flt Decay", "DECAY"), ("Flt Sustain", "SUSTAIN"), ("Flt Release", "RELEASE")]),
    ("ADSR 2", CREAM, [("VCA Attack", "ATTACK"), ("VCA Decay", "DECAY"), ("VCA Sustain", "SUSTAIN"), ("VCA Release", "RELEASE")]),
    ("ECHO", ECHO_C, [("Echo Rate", "RATE"), ("Repeats", "REPEATS"), ("Color", "COLOR"), ("Echo Mix", "MIX"),
                      ("uRate", "\u00b5RATE"), ("Halo", "HALO"), ("Reverb", "REVERB")]),
    ("REPEATER", "#FF6FB5", [("Pattern", "PATTERN"), ("Child 1", "CHILD A"), ("Child 2", "CHILD B"), ("Rep Clock", "CLOCK"),
                             ("Spread", "SPREAD"), ("Down/Up", "DOWN/UP")]),
    ("LFO-8", SIGNS_C, [("LFO Rate", "RATE"), ("LFO Depth", "DEPTH")]),
]
PK_TOP, PK_BH, PK_GAP, PK_HEAD = 112, 36, 4, 24


def picker_layout(param):
    """(option, x, y, w, label, colour) for every destination of param, and the headings."""
    opts = PCHOICES[param]
    idx = {name: i for i, name in enumerate(opts)}
    groups = [g for g in PICK_GROUPS if g[2][0][0] in idx]
    cols = []                                   # ADSR 1 and ADSR 2 share a column
    for g in groups:
        if g[0] == "ADSR 2":
            cols[-1].append(g)
        else:
            cols.append([g])
    gap = 10
    cw = (1200 - gap * (len(cols) - 1)) / len(cols)
    cells, heads, seen = [], [], set()
    for c, col in enumerate(cols):
        x = 40 + c * (cw + gap)
        y = PK_TOP
        for gname, hue, items in col:
            heads.append((gname, hue, x, y - 10))
            for name, lab in items:
                cells.append((idx[name], x, y, cw, lab, hue))
                seen.add(name)
                y += PK_BH + PK_GAP
            y += PK_HEAD + 8
    missing = [o for o in opts[1:] if o not in seen]
    if missing:
        raise SystemExit("build_skin: no picker group for %s" % missing)
    return cells, heads


def picker_bg(param):
    img = Image.new("RGBA", (W * S, H * S), hexc("#08090B"))
    d = ImageDraw.Draw(img)
    rr(d, (20, 14, 1260, 614), 18, fill=hexc("#14171B"), outline=hexc("#3A404A"), width=1)
    d.line([(40 * S, 72 * S), (1240 * S, 72 * S)], fill=hexc("#262B33"), width=S)
    _, heads = picker_layout(param)
    for gname, hue, x, y in heads:
        text(d, (x + 2, y), gname, F("SemiBold", 12), hexc(hue), "lm", 2.5)
    return finish(img)


def opener_img(w, h, fill=True):
    """A destination box: a panel (or just its outline, see-through, over a value label) with a chevron."""
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    if fill:
        rr(d, (0, 0, w, h), 10, fill=hexc(DISP), outline=hexc(LINE), width=1)
    else:
        rr(d, (0, 0, w, h), 10, fill=(15, 18, 21, 6), outline=hexc("#4A515C"), width=1)
        cx, cy = w - 24, h / 2
        d.polygon([((cx - 7) * S, (cy - 4) * S), ((cx + 7) * S, (cy - 4) * S), (cx * S, (cy + 4) * S)], fill=hexc(DIM))
    return finish(img)


def local_button(skin, file, img, bid, x, y, handle):
    """A button that sets a picker's UI-only value to bid (0 closes it)."""
    skin.image(file, img)
    w, h = img.size
    n = int(handle.split("/")[1])
    key = skin.define("lk_%d_%s_%s" % (bid, file, handle), [entry("Button", "Button", {
        "version": 2, "onImage": file, "offImage": file, "buttonId": bid, "numButtonsInGroup": n,
        "handleName": "Data", "gestureBehaviour": "Instant"}, 0, 0, w, h)])
    return custom(key, file, x, y, w, h, handle)


def picker_opener(skin, bid, x, y, w, h, param, handle, size=17):
    w, h = int(round(w)), int(round(h))
    return [image_entry(skin.image("pk_fill_%dx%d.png" % (w, h), opener_img(w, h, True)), x, y, w, h),
            value_label(skin, x + 16, y, w - 56, h, param, size, CREAM, False),
            local_button(skin, "pk_open_%dx%d.png" % (w, h), opener_img(w, h, False), bid, x, y, handle)]


def overlay(skin, file, inv):
    key = "ov_" + file
    skin.define(key, [image_entry(file, 0, 0, W, H)], ignore=True)
    skin.defs[key]["hideQLinkBounds"] = True
    c = custom(key, file + " backdrop", 0, 0, W, H)
    c["bounds"]["additionalInvalidatingHandles"] += inv
    return c


def dest_pickers(skin, slots, handle):
    """slots: (title, Dest parameter, colour), opened by values 1..len(slots) of handle."""
    comps = []
    n_loc = int(handle.split("/")[1])
    for k, (title, param, col) in enumerate(slots):
        inv = ["IndexedEnabling/%d/%d/%s" % (k + 1, n_loc, handle)]
        cells, _ = picker_layout(param)
        n = len(PCHOICES[param])
        kind = "out" if "Note A" in PCHOICES[param] else "mod"
        bgf = skin.image("pick_bg_%s.png" % kind, picker_bg(param).convert("RGB"))
        comps.append(overlay(skin, bgf, inv))
        t = canvas(240, 30)
        text(ImageDraw.Draw(t), (4, 15), title + "  \u2192", F("Bold", 16), hexc(col), "lm", 2.5)
        e = image_entry(skin.image("pick_title_%s.png" % re.sub(r"[^A-Za-z0-9]", "", title), finish(t)), 40, 29, 240, 30)
        e["bounds"]["additionalInvalidatingHandles"] += inv
        comps.append(e)
        c = value_label(skin, 250, 30, 600, 28, param, 16, CREAM, False)
        c["bounds"]["additionalInvalidatingHandles"] += inv
        comps.append(c)
        c = button(skin, "pk_off_%s_on.png" % kind, chip(96, 36, "OFF", True, CREAM), "pk_off_%s_off.png" % kind,
                   chip(96, 36, "OFF", False, CREAM), 0, n, 1028, 26, param)
        c["bounds"]["additionalInvalidatingHandles"] += inv
        comps.append(c)
        c = local_button(skin, "pk_done.png", chip(104, 36, "DONE", True, CREAM), 0, 1136, 26, handle)
        c["bounds"]["additionalInvalidatingHandles"] += inv
        comps.append(c)
        for o, x, y, w, lab, hue in cells:
            iw = int(round(w))
            base = "pk_%s_%d_%d" % (kind, o, iw)
            c = button(skin, base + "_on.png", chip(iw, PK_BH, lab, True, hue), base + "_off.png",
                       chip(iw, PK_BH, lab, False, hue), o, n, x, y, param)
            c["bounds"]["additionalInvalidatingHandles"] += inv
            comps.append(c)
    return comps


INK = "#141518"            # 1.0.1: ink on the brushed-silver faces (as Mates 1.3.1)
OUT_COLS = ["#FF7A59", "#FF6FB5", "#F5C542", "#5AB0FF"]


def inset(d, x, y, w, h, rad=10):
    """A dark window on a silver face, for touch chips and read-outs."""
    rr(d, (x, y, x + w, y + h), rad, fill=hexc(CARD_FILL), outline=hexc("#2A2D31"), width=1.2)


def silver_knob(skin, comps, img, cx, cy, r, param, col, bank, n, label=None, bip=False, val_w=110):
    th = TH_SILVER
    hw_knob(skin, comps, img, cx, cy, "dot", r, param, th, acc=col, bip=bip)
    d = ImageDraw.Draw(img)
    if label:
        hw_label(d, cx, cy - r - 22, label, th, 11, INK, sp=2.2, style="Light")
    comps.append(value_label(skin, cx - val_w / 2, cy + r + 10, val_w, 18, param, 13, INK))
    qbadge(d, cx, cy + r + 40, bank, n, col)
    return d


RT_ROW0, RT_ROWD = MOD_Y + 244, 76


def build_route(skin, els):
    th = TH_SILVER
    # ---- ROUTE FG (1.0.1: silver faces as Mates 1.3.1): four slots, each a destination, its mix and FG1-FG4's depth
    img, d = page_canvas("", "", 2, 1)
    comps = []
    w = (1236 - 3 * 18) / 4
    q = []
    for b in range(4):
        x = 22 + b * (w + 18)
        d = hw_panel(img, x, w, "ROUTE %d" % (b + 1), th, g_env)
        hw_label(d, x + 20, MOD_Y + 56, "DESTINATION", th, 10, INK, "ls", 2.0, "Light")
        comps += picker_opener(skin, b + 1, x + 18, MOD_Y + 66, w - 36, 64, "Route %d Dest" % (b + 1), RPICK, 19)
        hw_label(d, x + 20, MOD_Y + 160, "MIX", th, 10, INK, "ls", 2.0, "Light")
        inset(d, x + 14, MOD_Y + 168, w - 28, 42)
        chips_v(skin, comps, "Route %d Mode" % (b + 1), [("INV", 2), ("OR", 1), ("SUM", 0)], x + 22, MOD_Y + 174, w - 44, 30, CREAM)
        for k in range(4):
            cy = RT_ROW0 + k * RT_ROWD
            col = FG_COLS[k]
            p = "R%d FG%d" % (b + 1, k + 1)
            hw_knob(skin, comps, img, x + 46, cy, "dot", 20, p, th, acc=col, bip=True)
            d = ImageDraw.Draw(img)
            d.ellipse([(x + 86) * S, (cy - 19) * S, (x + 96) * S, (cy - 9) * S], fill=hexc(col))
            hw_label(d, x + 102, cy - 14, "FG%d" % (k + 1), th, 11, INK, "lm", 1.8)
            comps.append(value_label(skin, x + 86, cy - 3, w - 150, 24, p, 16, INK, False))
            qbadge(d, x + w - 34, cy - 12, b + 1, k + 1, col)
            if k < 3:
                d.line([((x + 16) * S, (cy + 38) * S), ((x + w - 16) * S, (cy + 38) * S)], fill=hexc(INK, 60), width=S)
        q.append((x + 4, RT_ROW0 - 34, w - 8, 4 * RT_ROWD - 4))
    comps.insert(0, image_entry(skin.image("bg_routefg.png", finish(img).convert("RGB")), 0, 0, W, H))
    tab(skin, "ROUTE FG", 4, comps, q, 1, closed=RPICK_CLOSED, pickers=dest_pickers(skin, ROUTE_SLOTS, RPICK))

    # ---- ROUTE RP (1.0.1: drawn natively in silver; it was the mock-up art): four outputs A-D
    img, d = page_canvas("", "", 2, 1)
    comps = []
    Y = MOD_Y
    for k, o in enumerate("ABCD"):
        x = 22 + k * (w + 18)
        col = OUT_COLS[k]
        d = hw_panel(img, x, w, "OUT %s" % o, th, g_note)
        d.rectangle([(x + 70) * S, (Y + 20) * S, (x + 110) * S, (Y + 24) * S], fill=hexc(col))
        # SOURCE: which sequence this output plays
        hw_label(d, x + 20, Y + 56, "SOURCE", th, 10, INK, "ls", 2.0, "Light")
        inset(d, x + 14, Y + 64, w - 28, 42)
        chips_v(skin, comps, "Out %s Src" % o, [("SEQ %d" % (i + 1), i) for i in range(4)], x + 20, Y + 70, w - 40, 30,
                col, gap=5)
        # DESTINATION (Q1)
        hw_label(d, x + 20, Y + 130, "DESTINATION", th, 10, INK, "ls", 2.0, "Light")
        qbadge(d, x + w - 34, Y + 125, 1, k + 1, col)
        comps += picker_opener(skin, k + 1, x + 14, Y + 138, w - 28, 56, "Out %s Dest" % o, OPICK, 18)
        # INTERVAL above the melody, for the NOTE destinations
        hw_label(d, x + 20, Y + 218, "INTERVAL", th, 10, INK, "ls", 2.0, "Light")
        hw_label(d, x + w - 20, Y + 218, "NOTE A / B / C", th, 9, INK, "rs", 1.5, "Light")
        inset(d, x + 14, Y + 226, w - 28, 84)
        names = ["UNISON", "3RD", "4TH", "5TH", "6TH", "OCT"]
        cw = (w - 28 - 12 - 2 * 6) / 3
        for i, lab in enumerate(names):
            iw = int(round(cw))
            cx_ = x + 20 + (i % 3) * (cw + 6)
            cy_ = Y + 232 + (i // 3) * 38
            base = "ivl_%d_%s_%s" % (iw, lab, col.strip("#"))
            comps.append(button(skin, base + "_on.png", chip(iw, 32, lab, True, col), base + "_off.png",
                                chip(iw, 32, lab, False, col), i, 6, cx_, cy_, "Out %s Interval" % o))
        # DEPTH (Q2), for every other destination
        silver_knob(skin, comps, img, x + w / 2, Y + 384, 26, "Out %s Depth" % o, col, 2, k + 1, "DEPTH")
        d = ImageDraw.Draw(img)
        # SHAPE of the modulation
        hw_label(d, x + 20, Y + 486, "SHAPE", th, 10, INK, "ls", 2.0, "Light")
        inset(d, x + 14, Y + 494, w - 28, 42)
        chips_v(skin, comps, "Out %s Shape" % o, [("STEPPED", 0), ("SMOOTH", 1)], x + 20, Y + 500, w - 40, 30, CREAM)
    comps.insert(0, image_entry(skin.image("bg_routerep.png", finish(img).convert("RGB")), 0, 0, W, H))
    tab(skin, "ROUTE RP", 3, comps, [(26, Y + 116, 1228, 84), (26, Y + 326, 1228, 140)], 1,
        closed=OPICK_CLOSED, pickers=dest_pickers(skin, OUT_SLOTS, OPICK))


def chips_v(skin, comps, param, items, x, y, w, h, col, gap=6, ring=None):
    """Like chips(), with explicit (label, value) pairs."""
    n = len(items)
    bw = (w - gap * (n - 1)) / n
    for i, (lab, val) in enumerate(items):
        bx = x + i * (bw + gap)
        iw = int(round(bw))
        base = "chip_%dx%d_%s_%s%s" % (iw, h, re.sub(r"[^A-Za-z0-9]", "", lab) or "X%d" % i, col.strip("#"),
                                       "_r" if ring else "")
        comps.append(button(skin, base + "_on.png", chip(iw, h, lab, True, col, ring=ring), base + "_off.png",
                            chip(iw, h, lab, False, col), val, n_choices(param), bx, y, param))


def toggle_chip(skin, comps, param, lab, x, y, w, h, col):
    base = "tchip_%dx%d_%s_%s" % (w, h, re.sub(r"[^A-Za-z0-9]", "", lab), col.strip("#"))
    comps.append(toggle(skin, base + "_on.png", chip(w, h, lab, True, col), base + "_off.png",
                        chip(w, h, lab, False, col), x, y, param))


def knob_grid(skin, comps, d, x, items, bank, ys=(272, 420), xs=(110, 286), r=30):
    """2 x 2 knobs, as on the WAVEFOLDER: (label, param, colour, bipolar, stepped)."""
    for i, (t, p, c, bip, step) in enumerate(items):
        cx, cy = x + xs[i % 2], MOD_Y + ys[i // 2]
        mlabel(d, cx, cy - 50, t)
        size = int(2 * r + 12)
        knob_ticks(d, cx, cy, r + 6, 5 if step else 11, bip)
        file = "knob_%d_%s_%d%d.png" % (size, c.strip("#"), int(bip), int(step))
        comps.append(knob(skin, file, knob_strip(size, c, bip, step), cx - size / 2, cy - size / 2, p))
        comps.append(value_label(skin, cx - 70, cy + 40, 140, 18, p, 13, DIM))
        qbadge(d, cx, cy + 68, bank, i + 1, c)


def knob_column(skin, comps, d, x, w, items, bank, y0=112, dy=108, r=22):
    """Knobs stacked down a narrow module: (label, param, colour, bipolar, stepped)."""
    for k, (t, p, c, bip, step) in enumerate(items):
        cx, cy = x + w / 2, MOD_Y + y0 + k * dy
        mlabel(d, cx, cy - 36, t, 11)
        size = int(2 * r + 12)
        knob_ticks(d, cx, cy, r + 6, 5 if step else 9, False)
        file = "knob_%d_%s_%d%d.png" % (size, c.strip("#"), int(bip), int(step))
        comps.append(knob(skin, file, knob_strip(size, c, bip, step), cx - size / 2, cy - size / 2, p))
        comps.append(value_label(skin, cx - w / 2 + 8, cy + 30, w - 16, 18, p, 13, DIM))
        qbadge(d, cx + r + 34, cy, bank, k + 1, c)


# ---------------------------------------------------------------- SIGNS
LANE_COLS = ["#4FD1C5", "#5AB0FF", "#8C9BFF", "#C9A0FF", "#FF6FB5", "#FF7A59", "#F5C542", "#A8E05F"]


def random_button(w, h, on):
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    col = "#3DD6C6"
    rr(d, (0.5, 0.5, w - 0.5, h - 0.5), 12, fill=hexc(col if on else DISP), outline=hexc(col), width=1.5)
    ink = hexc(DARK) if on else hexc(col)
    tw = 110 + 260
    x0 = (w - tw) / 2
    cx, cy, r = x0 + 40, h / 2, 32
    rr(d, (cx - r, cy - r, cx + r, cy + r), 10, outline=ink, width=3)
    for px, py in ((-14, -14), (14, -14), (0, 0), (-14, 14), (14, 14)):
        d.ellipse([(cx + px - 5) * S, (cy + py - 5) * S, (cx + px + 5) * S, (cy + py + 5) * S], fill=ink)
    text(d, (x0 + 100, h / 2 - 12), "RANDOM", F("Bold", 30), ink, "lm", 4.0)
    text(d, (x0 + 102, h / 2 + 22), "DEAL NEW DESTINATIONS", F("SemiBold", 11), hexc(DARK) if on else hexc(DIM), "lm", 1.6)
    return finish(img)


SG_SH, SG_SP, SG_POS = 9, 5, 32     # scope pictures: 9 shapes x 5 spreads (Friends.cpp kViewSignWave); 32 "now" steps


def sign_wave(ph, sh):
    """Friends.cpp signWave(): sine > triangle > saw > square, all rising through zero at phase 0."""
    ph -= math.floor(ph)
    si = math.sin(2 * math.pi * ph)
    tr = 4 * ph if ph < 0.25 else (2 - 4 * ph if ph < 0.75 else 4 * ph - 4)
    sw = 2 * ((ph + 0.5) % 1.0) - 1
    sq = 1.0 if ph < 0.5 else -1.0
    if sh < 1 / 3:
        a, b, t = si, tr, sh * 3
    elif sh < 2 / 3:
        a, b, t = tr, sw, sh * 3 - 1
    else:
        a, b, t = sw, sq, min(1.0, sh * 3 - 2)
    return a + (b - a) * t


def signs_scope_strip(w, h):
    def fr(i, img):
        sh = (i // SG_SP) / (SG_SH - 1)
        sp = (i % SG_SP) / (SG_SP - 1) / 8
        d = ImageDraw.Draw(img)
        for l in reversed(range(8)):
            pts = []
            for k in range(241):
                t = k / 240
                pts.append(((8 + (w - 16) * t) * S, (h / 2 - (h / 2 - 12) * sign_wave(t + l * sp, sh)) * S))
            d.line(pts, fill=hexc(LANE_COLS[l], 255 if l == 0 else 170), width=int((2.8 if l == 0 else 1.4) * S),
                   joint="curve")
    return strip(fr, SG_SH * SG_SP, w, h)


def signs_now_strip(w, h):
    def fr(i, img):
        x = 8 + (w - 16) * (i + 0.5) / SG_POS
        d = ImageDraw.Draw(img)
        d.line([(x * S, 6 * S), (x * S, (h - 6) * S)], fill=hexc("#FFFFFF", 150), width=int(1.4 * S))
        d.polygon([((x - 5) * S, 3 * S), ((x + 5) * S, 3 * S), (x * S, 9 * S)], fill=hexc("#FFFFFF", 220))
    return strip(fr, SG_POS, w, h)


def build_signs(skin, els):
    th = TH_SILVER
    img, d = page_canvas("LFO-8", "", 0, 0)
    comps = []
    Y = MOD_Y
    # ---- module 1: the sines and their four controls (1.0.1: silver face, as Mates 1.3.1)
    x, w = 22, 396
    d = hw_panel(img, x, w, "LFO-8", th, g_wave)
    # 1.1.0: the scope draws the lanes as they are (SHAPE x SPREAD), one cycle wide, lane 1 bold on top;
    # the "now" line crosses each lane where it is now
    sx, sy, sw, sh = x + 20, Y + 50, w - 40, 100
    scope_box(d, sx, sy, sw, sh, th)
    comps.append(view(skin, "sg_wave_%dx%d.png" % (sw, sh), signs_scope_strip(sw, sh), SG_SH * SG_SP, sx, sy,
                      "View Signs Wave", "signs scope"))
    comps.append(view(skin, "sg_now_%dx%d.png" % (sw, sh), signs_now_strip(sw, sh), SG_POS, sx, sy,
                      "View Signs Pos", "signs now"))
    hw_label(d, x + 120, Y + 180, "SYNC", th, 10, INK, "rs", 2.0, "Light")
    inset(d, x + 126, Y + 160, 152, 38)
    chips_v(skin, comps, "LFO Sync", [("FREE", 0), ("MPC", 1)], x + 132, Y + 164, 140, 30, SIGNS_C)
    for i, (t, p, c, bip) in enumerate([("RATE", "LFO Rate", SIGNS_C, False), ("DEPTH", "LFO Depth", SIGNS_C, False),
                                        ("SHAPE", "LFO Shape", SIGNS_C, False), ("SPREAD", "LFO Spread", SIGNS_C, False)]):
        silver_knob(skin, comps, img, x + (110, 286)[i % 2], Y + (256, 396)[i // 2], 28, p, c, 1, i + 1, t, bip)
    # LANE and LANE AMT: touch only (the destination cards set the lane too)
    d = ImageDraw.Draw(img)
    d.line([((x + 20) * S, (Y + 484) * S), ((x + w - 20) * S, (Y + 484) * S)], fill=hexc(INK, 60), width=S)
    for i, (t, p, c, bip) in enumerate([("LANE", "Lane", CREAM, False), ("LANE AMT", "Lane Amt", CREAM, True)]):
        kx = x + (40, 216)[i]
        hw_knob(skin, comps, img, kx + 22, Y + 524, "dot", 20, p, th, acc=c, bip=bip)
        d = ImageDraw.Draw(img)
        hw_label(d, kx + 54, Y + 514, t, th, 10, INK, "lm", 2.0, "Light")
        comps.append(value_label(skin, kx + 54, Y + 524, 110, 22, p, 14, INK, False))
    # ---- module 2: the 8 destinations and RANDOM
    x2 = x + w + 18
    w2 = 1258 - x2
    d = hw_panel(img, x2, w2, "DESTINATIONS", th, g_bars)
    cw = (w2 - 60) / 2
    for col in range(2):
        cx0 = x2 + 20 + col * (cw + 20)
        hw_label(d, cx0, Y + 78, "Q%d · LANES %d–%d" % (col + 2, col * 4 + 1, col * 4 + 4), th, 10, INK, "ls", 2.0, "Bold")
        for r_ in range(4):
            i = col * 4 + r_
            ry = Y + 88 + r_ * 58
            rw, rh = int(cw), 50
            rr(d, (cx0, ry, cx0 + rw, ry + rh), 10, fill=hexc(CARD_FILL), outline=hexc("#2A2D31"), width=1.2)
            d.ellipse([(cx0 + 12) * S, (ry + 13) * S, (cx0 + 36) * S, (ry + 37) * S], fill=hexc(LANE_COLS[i]))
            text(d, (cx0 + 24, ry + 25), str(i + 1), F("Bold", 12), hexc(DARK), "mm")
            comps.append(value_label(skin, cx0 + 48, ry + 6, rw - 90, 14, "Lane %d Amt" % (i + 1), 11, DIM, False))
            comps.append(value_label(skin, cx0 + 48, ry + 20, rw - 90, 24, "Lane %d Dest" % (i + 1), 16, CREAM, False))
            comps.append(view(skin, "lane_ring_%dx%d_%d.png" % (rw, rh, i), lane_ring_strip(rw, rh, i, LANE_COLS[i]), 8,
                              cx0, ry, "Lane", "lane ring %d" % i))
            comps.append(local_button(skin, "lane_open_%dx%d.png" % (rw, rh), opener_img(rw, rh, False), i + 1, cx0, ry,
                                      LPICK))
    # the dice box: RANDOM, and how many lanes it deals (the first N lanes only)
    boxw, boxh = 780, 150
    bx0, by0 = x2 + (w2 - boxw) / 2, Y + 352
    rr(d, (bx0, by0, bx0 + boxw, by0 + boxh), 14, fill=hexc(CARD_FILL), outline=hexc("#2A2D31"), width=1.2)
    bw_, bh_ = 420, 122
    comps.append(toggle(skin, "random_on.png", random_button(bw_, bh_, True), "random_off.png",
                        random_button(bw_, bh_, False), bx0 + 14, by0 + 14, "LFO Random"))
    lx0 = bx0 + 14 + bw_ + 20
    lw = bx0 + boxw - 14 - lx0
    mlabel(d, lx0, by0 + 32, "LANES", 10, FAINT, "ls", 1.8, "Bold")
    cwid = (lw - 3 * 6) / 4
    for k in range(8):
        iw = int(round(cwid))
        cxk = lx0 + (k % 4) * (cwid + 6)
        cyk = by0 + 44 + (k // 4) * 50
        base = "rlanes_%d_%d" % (iw, k)
        comps.append(button(skin, base + "_on.png", chip(iw, 42, str(k + 1), True, "#3DD6C6"),
                            base + "_off.png", chip(iw, 42, str(k + 1), False, "#3DD6C6"), k, 8, cxk, cyk, "LFO Rand Lanes"))
    bg = finish(img)
    comps.insert(0, image_entry(skin.image("bg_signs.png", bg.convert("RGB")), 0, 0, W, H))
    pk = dest_pickers(skin, [("LANE %d" % (i + 1), "Lane %d Dest" % (i + 1), LANE_COLS[i]) for i in range(8)], LPICK)
    cw_ = int(cw)
    q = [(x + 8, Y + 200, w - 16, 278), (x2 + 14, Y + 66, cw_ + 12, 246), (x2 + 20 + cw_ + 14, Y + 66, cw_ + 12, 246)]
    tab(skin, "LFO-8", 5, comps, q, closed=LPICK_CLOSED, pickers=pk)


# ---------------------------------------------------------------- ECHO
def section_head(d, x, w, title, sub, col):
    """A section title inside a wide module (no panel of its own)."""
    text(d, (x + w / 2, Y_SEC + 30), title, F("Bold", 20), hexc(CREAM), "ms", 4.0)
    if sub:
        text(d, (x + w / 2, Y_SEC + 47), sub, F("SemiBold", 10), hexc(col), "ms", 2.5)


Y_SEC = MOD_Y


PEDAL_TOP, PEDAL_BOT = "#2B6F86", "#163C4A"     # the ECHO enclosure: enamelled blue-teal


def pedal_enclosure(img, x0, y0, x1, y1):
    """A stompbox: enamelled metal with a soft top light, a bevel, corner screws, jacks on top."""
    w, h = x1 - x0, y1 - y0
    grad = Image.new("RGBA", (int(w * S), int(h * S)))
    gd = ImageDraw.Draw(grad)
    c0, c1 = hexc(PEDAL_TOP), hexc(PEDAL_BOT)
    for k in range(int(h * S)):
        t = (k / (h * S)) ** 0.8
        gd.line([(0, k), (w * S, k)], fill=tuple(int(c0[i] + (c1[i] - c0[i]) * t) for i in range(3)) + (255,))
    # fine metallic grain
    for k in range(0, int(w * S), 3):
        gd.line([(k, 0), (k, h * S)], fill=(255, 255, 255, 5 if (k // 3) % 2 else 0))
    mask = Image.new("L", grad.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * S - 1, h * S - 1], radius=26 * S, fill=255)
    # jacks on the top edge (IN, OUT L, OUT R), drawn first so the case sits over them
    d = ImageDraw.Draw(img)
    for jx in (x0 + 90, x1 - 170, x1 - 90):
        rr(d, (jx - 22, y0 - 8, jx + 22, y0 + 6), 4, fill=hexc("#8A9099"), outline=hexc("#3A3F46"), width=1)
        rr(d, (jx - 14, y0 - 12, jx + 14, y0 - 4), 3, fill=hexc("#5C626B"))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([(x0 + 4) * S, (y0 + 8) * S, (x1 + 4) * S, (y1 + 8) * S], radius=26 * S,
                                         fill=(0, 0, 0, 150))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(8 * S)))
    img.paste(grad, (int(x0 * S), int(y0 * S)), mask)
    d = ImageDraw.Draw(img)
    rr(d, (x0, y0, x1, y1), 26, outline=hexc("#0B1A20"), width=2)
    rr(d, (x0 + 3, y0 + 3, x1 - 3, y1 - 3), 23, outline=hexc("#5FA8C0", 90), width=1)
    for sx, sy in ((x0 + 22, y0 + 22), (x1 - 22, y0 + 22), (x0 + 22, y1 - 22), (x1 - 22, y1 - 22)):
        screw(d, sx, sy)
    for jx, lab in ((x0 + 90, "IN"), (x1 - 170, "OUT L"), (x1 - 90, "OUT R")):
        mlabel(d, jx, y0 + 20, lab, 9, "#BFE3EE", "ms", 1.5)
    return d


def footswitch(w, h, on, col):
    """A latching stomp switch with its LED above: knurled chrome, lit LED when on."""
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    cx, ly, cy, r = w / 2, 12, h - 42, 34
    if on:
        g = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(g).ellipse([(cx - 12) * S, (ly - 12) * S, (cx + 12) * S, (ly + 12) * S], fill=hexc(col, 170))
        img.alpha_composite(g.filter(ImageFilter.GaussianBlur(4 * S)))
        d = ImageDraw.Draw(img)
    d.ellipse([(cx - 6) * S, (ly - 6) * S, (cx + 6) * S, (ly + 6) * S], fill=hexc(col if on else "#3A1416"),
              outline=hexc("#0B0C0E"), width=S)
    # hex nut, then the knurled chrome cap (pressed in a little when latched)
    d.ellipse([(cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S], fill=hexc("#6E747C"), outline=hexc("#1A1D21"), width=S)
    rc = r - 9 - (1 if on else 0)
    for k in range(24):
        t = k / 24 * 2 * math.pi
        d.line([((cx + (rc - 3) * math.cos(t)) * S, (cy + (rc - 3) * math.sin(t)) * S),
                ((cx + rc * math.cos(t)) * S, (cy + rc * math.sin(t)) * S)], fill=hexc("#2E3237"), width=S)
    top = hexc("#E9EDF1" if not on else "#C9CED4")
    for k in range(int(rc - 3), 0, -1):
        t = k / rc
        c = tuple(int(top[i] * (0.62 + 0.38 * (1 - t))) for i in range(3)) + (255,)
        d.ellipse([(cx - k) * S, (cy - k - 1) * S, (cx + k) * S, (cy + k - 1) * S], fill=c)
    return finish(img)


def build_echo(skin, els):
    """ECHO (1.3.4): a stompbox. One display across the whole pedal (the repeats, with the eight
    zones along its bottom edge as touch segments), the 8 knobs in one row (Q-Link bank 1 on the
    left, bank 2 on the right), then the modes as latching footswitches."""
    img, d = page_canvas("", "", 0, 0)
    comps = []
    X0, Y0, X1, Y1 = 26, 70, 1254, 614
    d = pedal_enclosure(img, X0, Y0, X1, Y1)
    # ---- the display, whole width
    dx0, dy0, dx1, dy1 = X0 + 40, Y0 + 34, X1 - 40, Y0 + 166
    rr(d, (dx0 - 4, dy0 - 4, dx1 + 4, dy1 + 4), 12, fill=hexc("#0A1418"), outline=hexc("#071014"), width=2)
    rr(d, (dx0, dy0, dx1, dy1), 9, fill=hexc(DISP), outline=hexc("#1F3A44"), width=1)
    nb = 34
    for k in range(nb):
        bx = dx0 + 46 + k * (dx1 - dx0 - 70) / (nb - 1)
        for ch, cy in ((0, dy0 + 28), (1, dy0 + 66)):
            h_ = 30 * (0.92 ** k) * (1 if (k + ch) % 2 == 0 else 0.7)
            rr(d, (bx - 3, cy - h_ / 2, bx + 3, cy + h_ / 2), 3, fill=hexc(ECHO_C if k else CREAM))
    mlabel(d, dx0 + 14, dy0 + 32, "L", 9, FAINT, "ls"); mlabel(d, dx0 + 14, dy0 + 70, "R", 9, FAINT, "ls")
    d.line([((dx0 + 10) * S, (dy0 + 92) * S), ((dx1 - 10) * S, (dy0 + 92) * S)], fill=hexc("#1C2A30"), width=S)
    zy, zh = dy0 + 98, 28
    zw = (dx1 - dx0 - 20 - 7 * 6) / 8
    for z in range(8):
        zx = dx0 + 10 + z * (zw + 6)
        base = "zseg_%dx%d_%d" % (int(zw), zh, z)
        comps.append(button(skin, base + "_on.png", chip(int(zw), zh, "ZONE %d" % z, True, ECHO_C), base + "_off.png",
                            chip(int(zw), zh, "ZONE %d" % z, False, "#1C2A30"), z, 8, zx, zy, "Zone"))
    # ---- the knobs: bank 1 left, bank 2 right
    ky = Y0 + 244
    # 1.3.6: Level is back (Zone is touch-only, in the display); order chosen by the user
    # 1.4.1: user's order. LEVEL = the delay's own level; MIX = dry/wet for delay + reverb
    names = [("RATE", "Echo Rate", False, False), ("REPEATS", "Repeats", False, False), ("COLOUR", "Color", False, False),
             ("\u00b5RATE", "uRate", True, False), ("HALO", "Halo", False, False), ("LEVEL", "Echo Level", False, False),
             ("REVERB", "Reverb", False, False), ("MIX", "Echo Mix", False, False)]
    span = (X1 - X0 - 120) / 8
    for i, (t, p, bip, step) in enumerate(names):
        cx = X0 + 60 + span * (i + 0.5) + (14 if i >= 4 else -14)
        mlabel(d, cx, ky - 50, t, 12, "#D8EEF5", "ms", 2.0, "Bold")
        r = 32
        size = int(2 * r + 12)
        knob_ticks(d, cx, ky, r + 6, 5 if step else 11, bip)
        file = "knob_%d_%s_%d%d.png" % (size, CREAM.strip("#"), int(bip), int(step))
        comps.append(knob(skin, file, knob_strip(size, CREAM, bip, step), cx - size / 2, ky - size / 2, p))
        comps.append(value_label(skin, cx - 70, ky + 42, 140, 18, p, 13, "#D8EEF5"))
        qbadge(d, cx, ky + 70, 1 if i < 4 else 2, i % 4 + 1, CREAM)
    d.line([((X0 + 60 + span * 4) * S, (ky - 64) * S), ((X0 + 60 + span * 4) * S, (ky + 80) * S)], fill=hexc("#0F2A33"), width=S)
    # ---- footswitches: the modes, and the clock
    fy = Y0 + 362
    fw, fh = 120, 112
    for k, (lab, p, c) in enumerate((("HOLD", "Hold", "#FF5A4E"), ("FLIP", "Flip", "#FF5A4E"),
                                     ("SKEW", "Skew", "#F2C14E"), ("PING-PONG", "Ping-Pong", "#4ADE80"))):
        fx = X0 + 200 + k * 230
        comps.append(toggle(skin, "fsw_%s_on.png" % c.strip("#"), footswitch(fw, fh, True, c),
                            "fsw_%s_off.png" % c.strip("#"), footswitch(fw, fh, False, c), fx - fw / 2, fy, p))
        mlabel(d, fx, fy + fh + 22, lab, 12, "#D8EEF5", "ms", 2.0, "Bold")
    mlabel(d, X1 - 150, fy + 14, "CLOCK", 11, "#D8EEF5", "ms", 2.0, "Bold")
    chips_v(skin, comps, "Echo Sync", [("FREE", 0), ("MPC", 1)], X1 - 230, fy + 26, 160, 32, CREAM)
    # ---- the wordmark
    text(d, (X1 - 150, Y1 - 50), "ECHO", F("Bold", 30), hexc("#EAF7FB"), "ms", 10.0)
    text(d, (X1 - 150, Y1 - 30), "MODCONCEPTS", F("SemiBold", 9), hexc("#9CC7D4"), "ms", 3.0)
    bg = finish(img)
    comps.insert(0, image_entry(skin.image("bg_echo.png", bg.convert("RGB")), 0, 0, W, H))
    q = [(X0 + 40, ky - 70, span * 4 + 6, 162), (X0 + 74 + span * 4, ky - 70, span * 4 + 6, 162)]
    tab(skin, "ECHO", 2, comps, q)


# ---------------------------------------------------------------- REPEATER
def build_repeater(skin, els):
    """1.3.8: RHYTHM and MELODY on the left, the SEQUENCER on the right, all brushed silver."""
    img, d = page_canvas("REPEATER", "PRESS AGAIN: ROUTE", 2, 0)
    comps = []
    q = hw_repeater_modules(skin, comps, img)
    bg = finish(img)
    comps.insert(0, image_entry(skin.image("bg_repeat.png", bg.convert("RGB")), 0, 0, W, H))
    tab(skin, "REPEATER", 3, comps, q, 0)


# ---------------------------------------------------------------- FG
# FG_COLS: see SEQ_COLS
# 1.2.9: the FG page follows Mates 1.2's (design/pages_mod.py there): each generator with its
# picture and playhead, LOOP and RETRIG, EOR / EOC lights, where it goes (its routing slot: FG n
# is slot n's destination and FG n's depth into it), Rise / Fall / Slope / Depth on its Q-Link
# bank, and the nine CLOCK buttons while LOOP is on.
SH_RF, SH_FILL, SH_SL, PH_N = 5, 3, 3, 33      # must match Friends.cpp (fgBins, fgPhaseView)
G1_DISP = (MOD_Y + 58, 70)
G1_CHIP_Y = MOD_Y + 136
G1_BOX_Y, G1_BOX_H = MOD_Y + 188, 64
G1_ROW0, G1_ROWD = MOD_Y + 290, 50
G1_CLK_Y = MOD_Y + 476
CLOCK_LABELS = ["FREE", "\u00f78", "\u00f74", "\u00f73", "\u00d71", "\u00d72", "\u00d73", "\u00d74", "\u00d78"]


def fg_curve(x, slope):
    """Friends' FG law (1.4.0 tickFg circuit model): x is time along one stage, the level follows the
    integrator's charge law (LOG: RC toward a rail above the threshold, EXP: regenerative current)."""
    a = abs(slope)
    c = 0.0 if a < 0.002 else 0.04 / (a * a)
    if c == 0.0 or c > 400.0:
        return x
    n = math.log((1 + c) / c)
    if slope > 0:
        return c * math.exp(x * n) - c
    return 1 + c - (1 + c) * math.exp(-x * n)


def glow_line(img, pts, col, width=2.2, blur=4):
    g = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(g).line(pts, fill=hexc(col, 150), width=int(width * 3 * S), joint="curve")
    img.alpha_composite(g.filter(ImageFilter.GaussianBlur(blur * S)))
    ImageDraw.Draw(img).line(pts, fill=hexc(col), width=int(width * S), joint="curve")


def fg_shape_frames(w, h, col, pad=6, top=8, bottom=6):
    """One rise and fall across `fill` of the width, rising for its share, then flat at zero."""
    def fr(i, img):
        sl = i % SH_SL
        fi = (i // SH_SL) % SH_FILL
        rf = (i // (SH_SL * SH_FILL)) / (SH_RF - 1)
        slope = sl / (SH_SL - 1) * 2 - 1
        fill = 0.06 + 0.94 * fi / (SH_FILL - 1)
        gx0, gx1, gy0, gy1 = pad, w - pad, top, h - bottom
        pts = []
        for s_ in range(301):
            u = s_ / 300
            c = u / fill
            if c > 1.0:
                v = 0.0
            elif c <= rf and rf > 0:
                v = fg_curve(c / rf, slope)
            else:
                v = fg_curve(1 - (c - rf) / max(1e-6, 1 - rf), slope)
            pts.append(((gx0 + (gx1 - gx0) * u) * S, (gy1 - (gy1 - gy0) * v) * S))
        poly = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(poly).polygon([(gx0 * S, gy1 * S)] + pts + [(gx1 * S, gy1 * S)], fill=hexc(col, 46))
        img.alpha_composite(poly)
        d = ImageDraw.Draw(img)
        xr = gx0 + (gx1 - gx0) * rf * fill
        for yy in range(int(gy0), int(gy1), 6):
            d.line([(xr * S, yy * S), (xr * S, (yy + 3) * S)], fill=hexc("#3A404A"), width=S)
        glow_line(img, pts, col)
    return strip(fr, SH_RF * SH_FILL * SH_SL, w, h)


def fg_phase_frames(w, h, pad=6):
    def fr(i, img):
        if i == 0:
            return
        x = pad + (w - 2 * pad) * (i - 1) / (PH_N - 2)
        g = Image.new("RGBA", img.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(g)
        gd.line([(x * S, 4 * S), (x * S, (h - 4) * S)], fill=(255, 255, 255, 160), width=int(4 * S))
        img.alpha_composite(g.filter(ImageFilter.GaussianBlur(3 * S)))
        d = ImageDraw.Draw(img)
        d.line([(x * S, 4 * S), (x * S, (h - 4) * S)], fill=(255, 255, 255, 200), width=int(1.5 * S))
        d.ellipse([(x - 4) * S, 0, (x + 4) * S, 8 * S], fill=(255, 255, 255, 255))
    return strip(fr, PH_N, w, h)


def fg_led_frames(size, col, bit):
    """EOR (bit 1) or EOC (bit 2) of View FG n LEDs: 0 none, 1 EOR, 2 EOC, 3 both."""
    def fr(i, img):
        c = size / 2
        on = bool(i & bit)
        if on:
            g = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(g).ellipse([(c - 6) * S, (c - 6) * S, (c + 6) * S, (c + 6) * S], fill=hexc(col, 200))
            img.alpha_composite(g.filter(ImageFilter.GaussianBlur(2.5 * S)))
        ImageDraw.Draw(img).ellipse([(c - 5) * S, (c - 5) * S, (c + 5) * S, (c + 5) * S],
                                    fill=hexc(col) if on else hexc("#2A2F37"))
    return strip(fr, 4, size, size)


def small_chip(w, h, label, on, col, size=10, rad=6.0):
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    if on:
        rr(d, (0, 0, w, h), rad, fill=hexc(col))
    else:
        rr(d, (0, 0, w, h), rad, fill=hexc("#1B1E23"), outline=hexc(LINE), width=1)
    text(d, (w / 2, h / 2), label, F("SemiBold", size), hexc(DARK if on else DIM), "mm", 1.2)
    return finish(img)


TH_GREEN = dict(TH_BLACK, c0="#1F3B2D", c1="#0D1C15", edge="#2F5442", tick="#CFE3D6")


def fg_clk_btn(w, h, lab, on, col):
    img = canvas(w, h)
    d = ImageDraw.Draw(img)
    rr(d, (0, 0, w, h), 5, fill=hexc("#26292E" if on else "#0E1012"),
       outline=hexc(col if on else "#3A3D42"), width=1.6 if on else 1)
    text(d, (w / 2, h / 2), lab, F("Bold", 10), hexc(col if on else "#9A9EA5"), "mm", 0.8)
    return finish(img)


def arrow_band(img, p0, p1, width, head_w, head_l, col, label=None, label_col="#F4F5F6", size=15):
    """A thick graphic arrow from p0 to p1 (head at p1), with a label written along it."""
    x0, y0 = p0
    x1, y1 = p1
    L = math.hypot(x1 - x0, y1 - y0)
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    nx, ny = -uy, ux
    bx, by = x1 - ux * head_l, y1 - uy * head_l
    hw, hh = width / 2, head_w / 2
    pts = [(x0 + nx * hw, y0 + ny * hw), (bx + nx * hw, by + ny * hw), (bx + nx * hh, by + ny * hh), (x1, y1),
           (bx - nx * hh, by - ny * hh), (bx - nx * hw, by - ny * hw), (x0 - nx * hw, y0 - ny * hw)]
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([((px + 1.5) * S, (py + 3) * S) for px, py in pts], fill=(0, 0, 0, 110))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(2.5 * S)))
    ImageDraw.Draw(img).polygon([(px * S, py * S) for px, py in pts], fill=hexc(col))
    if label:
        ang = math.degrees(math.atan2(y1 - y0, x1 - x0))
        if ang > 90 or ang < -90:
            ang += 180
        f = F("Light", size)
        tw = int(ImageDraw.Draw(img).textlength(label, font=f) + len(label) * 4 * S) + 8 * S
        t = Image.new("RGBA", (tw, int(width * S)), (0, 0, 0, 0))
        text(ImageDraw.Draw(t), (tw / 2 / S, width / 2), label, f, hexc(label_col), "mm", 3.0)
        t = t.rotate(-ang, resample=Image.BICUBIC, expand=True)
        cx, cy = (x0 + bx) / 2, (y0 + by) / 2
        img.alpha_composite(t, (int(cx * S - t.width / 2), int(cy * S - t.height / 2)))


def cycle_btn(on, led="#FF3B30"):
    w, h = 44, 58
    img = canvas(w, h)
    lx, ly = w / 2, 9
    if on:
        g = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(g).ellipse([(lx - 9) * S, (ly - 9) * S, (lx + 9) * S, (ly + 9) * S], fill=hexc(led, 110))
        img.alpha_composite(g.filter(ImageFilter.GaussianBlur(2 * S)))
    d = ImageDraw.Draw(img)
    d.ellipse([(lx - 5.5) * S, (ly - 5.5) * S, (lx + 5.5) * S, (ly + 5.5) * S], fill=hexc(led if on else "#5A1C1A"),
              outline=hexc("#2A2D31"), width=S)
    knob_shadow(img, w / 2, 38, 15, 2, 2, 170)
    radial_disc(img, w / 2, 38, 16, "#3A3D42" if not on else "#2A2D31", "#0B0C0D", (-0.2, -0.3))
    d = ImageDraw.Draw(img)
    d.ellipse([(w / 2 - 16) * S, 22 * S, (w / 2 + 16) * S, 54 * S], outline=hexc("#000000"), width=S)
    return finish(img)


def build_fg(skin, els):
    """1.4.0: FG modules after a classic silver function generator (inspiration only): big graphic
    RISE / FALL arrows, CYCLE (loop) and RETRIG push buttons with red LEDs, a LOG - EXP slope knob,
    EOR / EOC lamps over a square-wave line."""
    img, d = page_canvas("FG · FUNCTION GENERATORS", "PRESS AGAIN: ROUTE", 2, 0)
    comps = []
    th = TH_SILVER
    INK = "#141518"
    w = (1236 - 3 * 18) / 4
    q = []
    Y = MOD_Y
    for g in range(4):
        x = 22 + g * (w + 18)
        n, col = g + 1, FG_COLS[g]
        d = hw_panel(img, x, w, "FG %d" % n, th, g_env)
        # the picture and its playhead
        dy0, dh = Y + 42, 60
        rr(d, (x + 16, dy0, x + w - 16, dy0 + dh), 6, fill=hexc("#050607"), outline=hexc(INK), width=1.4)
        sw, sh = int(w - 48), dh - 10
        comps.append(view(skin, "fg2_shape_%d.png" % n, fg_shape_frames(sw, sh, col), SH_RF * SH_FILL * SH_SL,
                          x + 24, dy0 + 5, "View FG%d Shape" % n))
        comps.append(view(skin, "fg2_phase_%d.png" % sw, fg_phase_frames(sw, sh), PH_N, x + 24, dy0 + 5, "View FG%d Phase" % n))
        # CYCLE (loop) and RETRIG push buttons with red LEDs
        for bx, lab, p in ((x + 40, "CYCLE", "FG%d Loop" % n), (x + 40, "RETRIG", "FG%d Retrig" % n)):
            pass
        comps.append(toggle(skin, "fg2_cyc_on.png", cycle_btn(True), "fg2_cyc_off.png", cycle_btn(False),
                            x + 18, Y + 112, "FG%d Loop" % n))
        hw_label(d, x + 66, Y + 145, "CYCLE", th, 12, INK, "lm", 3.0, "Light")
        comps.append(toggle(skin, "fg2_rtg_on.png", cycle_btn(True, "#FF8A00"), "fg2_rtg_off.png", cycle_btn(False, "#FF8A00"),
                            x + 18, Y + 318, "FG%d Retrig" % n))
        hw_label(d, x + 40, Y + 386, "RETRIG", th, 10, INK, "mm", 2.0, "Light")
        # the two arrows: RISE climbs to the right, FALL comes back down to the left
        arrow_band(img, (x + 14, Y + 238), (x + w - 6, Y + 184), 15, 30, 20, "#3A3E44", "RISE", "#D7DADF", 11)
        arrow_band(img, (x + w - 20, Y + 222), (x + 10, Y + 290), 15, 30, 20, "#3A3E44", "FALL", "#D7DADF", 11)
        d = ImageDraw.Draw(img)
        rx, ry = x + w - 58, Y + 146
        hw_knob(skin, comps, img, rx, ry, "cream", 21, "FG%d Rise" % n, th, edge="#25272B")
        d = ImageDraw.Draw(img)
        comps.append(value_label(skin, rx - 92, ry - 9, 60, 18, "FG%d Rise" % n, 13, INK, False))
        qbadge(d, rx - 62, ry + 16, n, 1, col)
        fx, fy = x + w - 58, Y + 278
        hw_knob(skin, comps, img, fx, fy, "cream", 21, "FG%d Fall" % n, th, edge="#25272B")
        d = ImageDraw.Draw(img)
        comps.append(value_label(skin, fx - 92, fy + 6, 60, 18, "FG%d Fall" % n, 13, INK, False))
        qbadge(d, fx - 62, fy + 30, n, 2, col)
        # LOG - EXP slope, DEPTH
        sx, sy = x + w - 58, Y + 356
        hw_arc(d, sx, sy, 32, -125, 125, INK, 1.6)
        hw_label(d, sx - 38, sy + 26, "LOG", th, 11, INK, sp=2.0, style="Light")
        hw_label(d, sx + 38, sy + 26, "EXP", th, 11, INK, sp=2.0, style="Light")
        hw_knob(skin, comps, img, sx, sy, "cream", 18, "FG%d Slope" % n, th, edge="#25272B")
        d = ImageDraw.Draw(img)
        qbadge(d, sx, sy + 49, n, 3, col)
        dx_, dy_ = x + 124, Y + 356
        hw_knob(skin, comps, img, dx_, dy_, "dot", 18, "R%d FG%d" % (n, n), th, acc=col, bip=True)
        d = ImageDraw.Draw(img)
        hw_label(d, dx_, dy_ - 32, "DEPTH", th, 11, INK, sp=2.5, style="Light")
        comps.append(value_label(skin, dx_ - 40, dy_ + 25, 80, 16, "R%d FG%d" % (n, n), 12, INK))
        qbadge(d, dx_, dy_ + 49, n, 4, col)
        # TO
        hw_label(d, x + 18, Y + 428, "TO", th, 11, INK, "lm", 3.0, "Light")
        comps += picker_opener(skin, g + 1, x + 44, Y + 412, int(w - 62), 32, "Route %d Dest" % n, RPICK, 15)
        # EOR / EOC lamps over a square-wave line
        for bit, lx, lab in ((1, x + 52, "EOR"), (2, x + w / 2 + 24, "EOC")):
            d.ellipse([(lx - 8) * S, (Y + 462 - 8) * S, (lx + 8) * S, (Y + 462 + 8) * S], fill=hexc("#1A1C1F"))
            comps.append(view(skin, "fg_led_%d_%d.png" % (n, bit), fg_led_frames(16, col, bit), 4,
                              lx - 8, Y + 454, "View FG%d LEDs" % n, "View FG%d %s" % (n, lab)))
            hw_label(d, lx + 14, Y + 462, lab, th, 11, INK, "lm", 2.5, "Light")
        sq = [(x + 18, Y + 488), (x + 34, Y + 488), (x + 34, Y + 476), (x + 70, Y + 476), (x + 70, Y + 488),
              (x + w / 2 + 6, Y + 488), (x + w / 2 + 6, Y + 476), (x + w / 2 + 42, Y + 476), (x + w / 2 + 42, Y + 488),
              (x + w - 18, Y + 488)]
        _ln(d, sq, INK, 2)
        # CLOCK: nine small buttons while CYCLE is on
        looping = ["IndexedEnabling/1/2/%s" % P("FG%d Loop" % n)]
        cw = w - 36
        ids = list(range(9))
        bw = (cw - 2 * 8) / 9
        for j, k in enumerate(ids):
            iw = int(round(bw)) + 1
            c = button(skin, "fgclk2_%d_%d_%s_on.png" % (iw, k, col.strip("#")), fg_clk_btn(iw, 20, CLOCK_LABELS[k], True, col),
                       "fgclk2_%d_%d_off.png" % (iw, k), fg_clk_btn(iw, 20, CLOCK_LABELS[k], False, col),
                       k, 9, x + 18 + j * (bw + 1), Y + 500, "FG%d Clock" % n)
            c["bounds"]["additionalInvalidatingHandles"] += looping
            comps.append(c)
        note = canvas(int(cw), 20)
        text(ImageDraw.Draw(note), (cw / 2, 10), "CYCLE TO CLOCK", F("Light", 10), hexc(INK), "mm", 2.5)
        ne = image_entry(skin.image("fgclk2_note_%d.png" % int(cw), finish(note)), x + 18, Y + 500, int(cw), 20)
        ne["bounds"]["additionalInvalidatingHandles"].append("IndexedEnabling/0/2/%s" % P("FG%d Loop" % n))
        comps.append(ne)
        q.append((x + 6, Y + 104, w - 12, 300))
    bg = finish(img)
    comps.insert(0, image_entry(skin.image("bg_fg.png", bg.convert("RGB")), 0, 0, W, H))
    tab(skin, "FG", 4, comps, q, 0, closed=RPICK_CLOSED, pickers=dest_pickers(skin, ROUTE_SLOTS, RPICK))


# ============================================================ Q-Links
def row_map(rows):
    m = {"Q-Link %d" % i: -1 for i in range(1, 17)}
    for r, names in enumerate(rows):
        for c, n in enumerate(names):
            if n:
                m["Q-Link %d" % (13 - 4 * r + c)] = PIDX[n]
    return m


def column_map(cols):
    m = {"Q-Link %d" % i: -1 for i in range(1, 17)}
    for c, names in enumerate(cols):
        for r, n in enumerate(names):
            if n:
                m["Q-Link %d" % (13 + c - 4 * r)] = PIDX[n]
    return m


def qlinks():
    def entry_(tab_, sub, direction, m):
        return {"Tab": tab_, "SubTab": sub, "Bank Direction": direction, "Q-Links": m}
    program = ["Cutoff", "Res", "Flt Env Depth", "Decay", "Fold Blend", "Fold Shape", "Fold Gain", "Mix Sub",
               "Echo Rate", "Repeats", "Color", "Echo Mix", "Parent", "Length", "Spread", "LFO Depth"]
    return {
        "version": 4,
        "info": {"version": 1, "type": "CompleteDescription"},
        "Screen Mode Q-Links": {"version": 4, "map": [
            entry_(1, 1, "RowTopDown", row_map([["Octave A", "Shape A", "Tune A", "FM B>A"],
                                                ["Octave B", "Shape B", "Fine B", "FM A>B"],
                                                ["Fold Gain", "Fold Blend", "Fold Shape", "Symmetry"]])),
            entry_(1, 2, "RowTopDown", row_map([["Press To", "Press Amt", "Slide To", "Slide Amt"]])),
            entry_(2, 1, "RowTopDown", row_map([["Mix A", "Mix B", "Mix Fold", "Mix Sub"],
                                                ["Cutoff", "Res", "Notch", "Flt Env Depth"],
                                                ["Flt Attack", "Flt Decay", "Flt Sustain", "Flt Release"],
                                                ["Attack", "Decay", "Sustain", "Release"]])),
            entry_(3, 1, "RowTopDown", row_map([["Echo Rate", "Repeats", "Color", "uRate"],
                                                ["Halo", "Echo Level", "Reverb", "Echo Mix"]])),
            entry_(6, 1, "RowTopDown", row_map([["LFO Rate", "LFO Depth", "LFO Shape", "LFO Spread"],
                                                ["Lane %d Dest" % i for i in range(1, 5)],
                                                ["Lane %d Dest" % i for i in range(5, 9)]])),
            entry_(4, 1, "RowTopDown", row_map([["Parent", "Child 1", "Child 2", "Child 3"],
                                                ["Scale", "Length", "Spread", "Down/Up"],
                                                ["Rep Clock", "Rep Gate", None, None]])),
            entry_(4, 2, "RowTopDown", row_map([["Out %s Dest" % o for o in "ABCD"],
                                                ["Out %s Depth" % o for o in "ABCD"]])),
            entry_(5, 1, "Column", column_map([["FG%d Rise" % g, "FG%d Fall" % g, "FG%d Slope" % g, "R%d FG%d" % (g, g)]
                                               for g in range(1, 5)])),
            entry_(5, 2, "Column", column_map([["R%d FG%d" % (s, g) for g in range(1, 5)] for s in range(1, 5)])),
        ]},
        "Program Mode Q-Links": {"Q-Link %d" % (i + 1): PIDX[k] for i, k in enumerate(program)},
    }


def main():
    els = load_layout()
    skin = Skin()
    for step in (build_cosc, build_expr, build_fltr, build_echo, build_signs, build_repeater, build_fg, build_route):
        print(step.__name__, "...", flush=True)
        step(skin, els)
    order = {}
    skin.tabs.sort(key=lambda t: (t["fnKeyIndex"], t["fnKeySubIndex"]))
    tui = {"pageData": {
        "version": 1,
        "componentDefinitions": {
            "version": 2,
            "importFiles": ["/usr/share/Akai/Content/Synths/Generic/Generic Knob Overlay.json"],
            "localComponentDefinitions": [{"key": k, "value": v} for k, v in skin.defs.items()]},
        "info": {"version": 1, "type": "CompleteDescription"},
        "tabs": skin.tabs}}
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)
    with open(os.path.join(OUT, "TUI.json"), "w") as f:
        json.dump(tui, f, indent=1)
    with open(os.path.join(OUT, "Q-Links.json"), "w") as f:
        json.dump(qlinks(), f, indent=1)
    total = 0
    for name, img in skin.images.items():
        path = os.path.join(OUT, name)
        if img.mode == "RGBA":
            img = img.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
        img.save(path, optimize=True)
        total += os.path.getsize(path)
    print("skin: %d images, %.1f MB, %d components, %d tabs -> %s" % (
        len(skin.images), total / 1e6, len(skin.defs), len(skin.tabs), OUT))
    del order


if __name__ == "__main__":
    main()
