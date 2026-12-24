"""
Assemble the frames written by scripts/demo/record.mjs into a GIF.

    python scripts/demo/make_gif.py <frames-dir> <out.gif> <width> <colors>

All frames share one palette, so colours do not flicker between frames. The
palette is seeded with the site's accent colours: they cover few pixels, and
a palette built from the frames alone would merge them into gray.
"""
import json
import sys
from PIL import Image
src, out, width, colors = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
meta = json.load(open(f"{src}/frames.json"))
frames = [Image.open(f"{src}/{f['file']}").convert("RGB") for f in meta["frames"]]
h = round(meta["H"] * width / meta["W"])
frames = [im.resize((width, h), Image.LANCZOS) for im in frames]
# One palette for all frames, built from a strip of samples across the recording.
picks = frames[::max(1, len(frames) // 8)] + [frames[-1]]
# Swatches of the site's accent colours, so rare but important colours (the
# speed-test bar, side dots) get palette entries.
KEY = ["#338ced", "#e76624", "#f5f3ee", "#8b8a93", "#3a3a41"]
card = (0x16, 0x16, 0x1a)
def mix(hexc, a):
    c = tuple(int(hexc[i:i + 2], 16) for i in (1, 3, 5))
    return tuple(round(a * c[k] + (1 - a) * card[k]) for k in range(3))
sw = [mix(k, a) for k in KEY for a in (1.0, 0.6, 0.26)]
swh = 40
strip = Image.new("RGB", (width, h * len(picks) + swh * 4))
for i, im in enumerate(picks):
    strip.paste(im, (0, i * h))
bw = width // len(sw)
for j, c in enumerate(sw):
    strip.paste(Image.new("RGB", (bw, swh * 4), c), (j * bw, h * len(picks)))
pal = strip.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)
q = [im.quantize(palette=pal, dither=Image.Dither.NONE) for im in frames]
q[0].save(out, save_all=True, append_images=q[1:], duration=[f["ms"] for f in meta["frames"]], loop=0, optimize=True, disposal=1)
print(out, width, h, len(q), "frames", round(sum(f["ms"] for f in meta["frames"]) / 1000, 1), "s")
