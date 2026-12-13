#!/usr/bin/env python3
"""Draw each tab of skins/TUI.json as the MPC would, with the parameters at their defaults
(or key=value overrides of normalised values: python3 design/preview_skin.py OUTDIR "Parent=0.3").
Rough: labels use Fira Sans, the Q-Link frame is the first bank's."""
import json
import os
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SK = os.path.join(ROOT, "skins")


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "previews")
    os.makedirs(out, exist_ok=True)
    params = json.load(open(os.path.join(ROOT, "build", "params.json")))["params"]
    norm = {p["index"]: p["default"] for p in params}
    disp = {p["index"]: p["display"] for p in params}
    extra = sys.argv[2:]
    if extra and extra[0].startswith("@"):
        extra = open(extra[0][1:]).read().split("\n")
    local = {}
    for a in [e for e in extra if e and e.startswith("Local:")]:
        k, v = a[6:].split("=")
        local[k] = int(v)
    for a in [e for e in extra if e and not e.startswith("Local:")]:
        k, v = a.split("=")
        idx = next(p["index"] for p in params if p["name"] == k)
        norm[idx] = float(v)
        disp[idx] = "%s" % v
    tui = json.load(open(os.path.join(SK, "TUI.json")))["pageData"]
    defs = {d["key"]: d["value"] for d in tui["componentDefinitions"]["localComponentDefinitions"]}
    font = ImageFont.truetype(os.path.join(HERE, "fonts", "FiraSans-SemiBold.ttf"), 15)
    cache = {}

    def img(name):
        if name not in cache:
            cache[name] = Image.open(os.path.join(SK, name)).convert("RGBA")
        return cache[name]

    def draw(canvas, comp, ox, oy, handle):
        for hd in comp["bounds"].get("additionalInvalidatingHandles", []):
            if hd.startswith("IndexedEnabling/"):      # shown only while that parameter has that value
                parts = hd.split("/")
                v, n, par = int(parts[1]), int(parts[2]), "/".join(parts[3:])
                cur = local.get(par.split("/")[-1], 0) if par.startswith("Local/") else \
                    round(norm.get(int(par.split()[-1]), 0) * (n - 1))
                if cur != v:
                    return
        b = [float(v) for v in comp["bounds"]["bounds"].split()]
        x, y, w, h = ox + b[0], oy + b[1], b[2], b[3]
        cd = comp["componentData"]
        remap = {m["key"]: m["value"] for m in comp["handle remapping"]["map"]}
        hnd = remap.get("Data", handle)
        pidx = int(hnd.split()[-1]) if hnd and hnd.startswith("Parameter") else None
        t, data = cd["type"], cd["data"]
        if t == "Image":
            canvas.alpha_composite(img(data["image"]), (int(x), int(y)))
        elif t == "Knob":
            im = img(data["filmStrip"])
            n = data["numFrames"]
            fh = im.height // n
            f = min(n - 1, max(0, round(norm.get(pidx, 0) * (n - 1)))) if pidx is not None else 0
            canvas.alpha_composite(im.crop((0, f * fh, im.width, (f + 1) * fh)), (int(x), int(y)))
        elif t == "Button":
            n = data["numButtonsInGroup"]
            v = norm.get(pidx, 0)
            on = round(v * (n - 1)) == data["buttonId"] if n > 1 else v >= 0.5
            canvas.alpha_composite(img(data["onImage"] if on else data["offImage"]), (int(x), int(y)))
        elif t == "Label":
            s = disp.get(pidx, "")
            col = data["textStyle"]["colour"]
            rgba = (int(col[2:4], 16), int(col[4:6], 16), int(col[6:8], 16), 255)
            d = ImageDraw.Draw(canvas)
            tw = d.textlength(s, font=font)
            cx = x + (w - tw) / 2 if data["textStyle"]["justification"].startswith("horiz") else x
            d.text((cx, y + h / 2), s, font=font, fill=rgba, anchor="lm")
        elif t in defs:
            for child in defs[t]["componentsData"]:
                draw(canvas, child, x, y, hnd)

    for i, tab in enumerate(tui["tabs"]):
        canvas = Image.new("RGBA", (1280, 628), (14, 16, 19, 255))
        for comp in defs[tab["componentName"]]["componentsData"]:
            draw(canvas, comp, 0, 0, None)
        if tab["qlinkBoundsData"]:
            x, y, w, h = [float(v) for v in tab["qlinkBoundsData"][0].split()]
            ImageDraw.Draw(canvas).rounded_rectangle([x, y, x + w, y + h], 12, outline=(255, 255, 255, 255), width=2)
        name = "%d_%d_%s.png" % (tab["fnKeyIndex"] + 1, tab["fnKeySubIndex"] + 1, tab["tabName"].replace(" ", "_"))
        canvas.convert("RGB").save(os.path.join(out, name))
        print(name)


if __name__ == "__main__":
    main()
