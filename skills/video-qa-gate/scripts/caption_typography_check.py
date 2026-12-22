#!/usr/bin/env python3
"""caption_typography_check.py SPEC.json [--root REPO]

Rendered-caption typography gate for mixed Arabic + English lines (owner 2026-12-12, house typography.*).
SPEC.json:
  {"kit": "brand-kit.json",
   "samples": [{"id", "image": frame.png | "video": final.mp4 + "t": s,
                "line_dir": "rtl",                       # the caption line direction (Arabic lines: rtl)
                "runs": [{"text", "script": "ar"|"latin", "box": {x,y,w,h}, "font_px", "weight", "fill": [r,g,b]}]}]}
Runs are in LOGICAL order (reading order of the caption text). Each run box is the run's ink area with a few px margin.
Checks per sample:
  font_pairing   each run's pixels match the brand kit font declared for its script (fonts.arabic / fonts.latin), rendered
                 with the same text, compared by best-shift IoU (typography.checks.font_match_iou_min and a margin over the
                 other fonts of the pair and system fallbacks)
  script_mixing  a run that matches the OTHER script's font better than its own fails; tofu (.notdef hollow boxes) fails;
                 a run closer to a system fallback font fails
  direction      RTL line: logical runs go right to left; inside a Latin run the words keep LTR order; Arabic runs are
                 joined (not isolated letters)
  missing_glyph  characters not covered by the declared font fail
Exit 0 pass, 1 FAIL, 2 bad input."""
import argparse, json, os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "../../.."))
sys.path.insert(0, os.path.join(ROOT, "shared/scripts"))
import house_standards  # noqa: E402

FALLBACKS = ["/usr/share/fonts/truetype/sand-box/google/Noto Sans Arabic/NotoSansArabic-VariableFont_wdth,wght.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
             "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"]


def is_arabic(s):
    return any("\u0600" <= c <= "\u06ff" or "\ufb50" <= c <= "\ufdff" or "\ufe70" <= c <= "\ufeff" for c in s)


def load_frame(s, base):
    if s.get("image"):
        return Image.open(os.path.join(base, s["image"])).convert("RGB")
    import shutil, subprocess, io
    raw = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-ss", str(s["t"]), "-i", os.path.join(base, s["video"]), "-frames:v", "1",
                          "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=True, timeout=60).stdout
    return Image.open(io.BytesIO(raw)).convert("RGB")


def run_mask(img, box, fill, tol=70):
    x, y, w, h = (int(box[k]) for k in ("x", "y", "w", "h"))
    crop = np.asarray(img)[max(0, y):y + h, max(0, x):x + w].astype(np.int16)
    if fill is not None:
        m = np.abs(crop - np.array(fill, np.int16)).max(axis=2) <= tol
    else:
        g = crop.mean(axis=2)
        m = g > (g.min() + g.max()) / 2 if g.max() - g.min() > 40 else np.zeros(g.shape, bool)
    ys, xs = np.nonzero(m)
    if not len(xs):
        return None, None
    m = m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    return m, (max(0, x) + int(xs.min()), max(0, y) + int(ys.min()), max(0, x) + int(xs.max()) + 1, max(0, y) + int(ys.max()) + 1)


def render_text(font_path, text, px, weight, direction):
    f = ImageFont.truetype(font_path, px, layout_engine=ImageFont.Layout.RAQM)
    try:
        if weight and hasattr(f, "get_variation_axes"):
            axes = f.get_variation_axes()
            vals = []
            for a in axes:
                nm = a["name"].decode() if isinstance(a["name"], bytes) else str(a["name"])
                vals.append(weight if "Weight" in nm else a["default"])
            f.set_variation_by_axes(vals)
    except (OSError, AttributeError, KeyError, ValueError, TypeError):
        pass
    W, H = int(px * (len(text) + 2) * 1.2) + 20, int(px * 3) + 20
    im = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(im)
    kw = {"direction": direction, "language": "ar"} if direction == "rtl" else {}
    d.text((10, px), text, font=f, fill=255, anchor="ls", **kw)
    a = np.asarray(im) > 110
    ys, xs = np.nonzero(a)
    if not len(xs):
        return None
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def iou(a, b, shift=3):
    best = 0.0
    for dy in range(-shift, shift + 1):
        for dx in range(-shift, shift + 1):
            H = max(a.shape[0], b.shape[0]) + 2 * shift + abs(dy)
            W = max(a.shape[1], b.shape[1]) + 2 * shift + abs(dx)
            A = np.zeros((H, W), bool); B = np.zeros((H, W), bool)
            oy, ox = shift + abs(dy), shift + abs(dx)
            A[oy:oy + a.shape[0], ox:ox + a.shape[1]] = a
            B[oy + dy:oy + dy + b.shape[0], ox + dx:ox + dx + b.shape[1]] = b
            u = (A | B).sum()
            if u:
                best = max(best, float((A & B).sum()) / float(u))
    return best


def tofu(mask):
    """A .notdef box: a hollow rectangle whose border is ink and whose inside is empty."""
    from scipy import ndimage
    lab, n = ndimage.label(mask, structure=np.ones((3, 3)))
    hits = 0
    for k in range(1, n + 1):
        ys, xs = np.nonzero(lab == k)
        h, w = ys.max() - ys.min() + 1, xs.max() - xs.min() + 1
        if h < 8 or w < 5:
            continue
        c = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        t = max(1, int(round(min(h, w) * 0.3)))          # border band: .notdef strokes are thick in pixel fonts
        border = min(c[:t].mean(), c[-t:].mean(), c[:, :t].mean(), c[:, -t:].mean())
        inner = c[t:h - t, t:w - t]
        if border > 0.85 and inner.size and inner.mean() < 0.08 and 0.4 <= w / h <= 1.2:
            hits += 1
    return hits


def check_sample(s, kit, root, T, base):
    res = []
    def add(check, ok, note, run=None):
        res.append({"sample": s["id"], "run": run, "check": check, "ok": bool(ok), "note": note})
    fonts = kit.get("fonts", {})
    lic = {e.get("family"): e for e in fonts.get("licences") or []}
    def path_of(fam):
        e = lic.get(fam)
        return os.path.join(root, e["file"]) if e and e.get("file") else None
    declared = {"ar": path_of(fonts.get("arabic")), "latin": path_of(fonts.get("latin") or fonts.get("latinDisplay"))}
    if not declared["ar"] or not declared["latin"]:
        add("kit", False, "kit lacks fonts.arabic / fonts.latin with licence file paths"); return res
    img = load_frame(s, base)
    C = T["checks"]
    placed = []
    for i, r in enumerate(s["runs"]):
        text = r["text"]
        script = "ar" if is_arabic(text) else "latin"
        if r.get("script") and r["script"] != script:
            add("script_mixing", False, f"run declared {r['script']} but its letters are {script}", text)
        m, ink = run_mask(img, r["box"], r.get("fill"))
        if m is None:
            add("found", False, "no text ink in the run box", text); continue
        placed.append((i, script, ink))
        px = int(r.get("font_px", 78)); wt = r.get("weight")
        own = declared[script]; other = declared["latin" if script == "ar" else "ar"]
        d = "rtl" if script == "ar" else "ltr"
        ref_own = render_text(own, text, px, wt, d)
        s_own = iou(m, ref_own) if ref_own is not None else 0.0
        ref_other = render_text(other, text, px, wt, d)
        s_other = iou(m, ref_other) if ref_other is not None else 0.0
        fb = []
        for fp in FALLBACKS:
            if os.path.exists(fp):
                rr = render_text(fp, text, px, wt, d)
                fb.append((os.path.basename(fp), iou(m, rr) if rr is not None else 0.0))
        best_fb = max([v for _, v in fb] or [0.0])
        add("font_pairing", s_own >= C["font_match_iou_min"] and s_own >= s_other + C["font_match_margin_min"],
            f"{script} run IoU own {s_own:.2f}, other script font {s_other:.2f}", text)
        if s_other > s_own:
            add("script_mixing", False, f"{script} run looks like the other script's font (IoU {s_other:.2f} > own {s_own:.2f})", text)
        if best_fb > s_own + 0.02:
            add("script_mixing", False, f"run looks like a system fallback font ({max(fb, key=lambda x: x[1])[0]} IoU {best_fb:.2f} > own {s_own:.2f})", text)
        tb = tofu(m)
        if tb:
            add("script_mixing", False, f"{tb} tofu/missing-glyph box(es)", text)
        from fontTools.ttLib import TTFont
        cmap = TTFont(own).getBestCmap()
        miss = sorted({c for c in text if not c.isspace() and ord(c) not in cmap})
        if miss:
            add("missing_glyph", False, f"declared font lacks {miss}", text)
        if script == "ar" and len([c for c in text if c.isalpha()]) > 1:
            iso = render_text(own, " ".join(text), px, wt, "rtl")   # letters separated: broken joins
            joined = ref_own
            if iso is not None and joined is not None:
                wj, wi, wm_ = joined.shape[1], iso.shape[1], m.shape[1]
                if abs(wm_ - wi) < abs(wm_ - wj) and iou(m, iso) > s_own:
                    add("direction", False, "Arabic letters look isolated: broken joins", text)
    # direction: logical order vs x position
    if s.get("line_dir", "rtl") == "rtl" and len(placed) > 1:
        for (i1, s1, b1), (i2, s2, b2) in zip(placed, placed[1:]):
            c1, c2 = (b1[0] + b1[2]) / 2, (b2[0] + b2[2]) / 2
            if c2 > c1:
                add("direction", False, f"run {i2} ('{s['runs'][i2]['text']}') is right of run {i1} ('{s['runs'][i1]['text']}'): RTL order broken")
    for i, script, ink in placed:
        r = s["runs"][i]
        words = r["text"].split()
        if script == "latin" and len(words) > 1 and r.get("word_boxes"):
            xs = [b["x"] for b in r["word_boxes"]]
            if xs != sorted(xs):
                add("direction", False, "Latin words inside the run are not in LTR order", r["text"])
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("spec"); ap.add_argument("--root", default=ROOT); ap.add_argument("--report")
    a = ap.parse_args(argv)
    try:
        base = os.path.dirname(os.path.abspath(a.spec))
        spec = json.load(open(a.spec, encoding="utf-8"))
        kit = json.load(open(os.path.join(base, spec["kit"]), encoding="utf-8"))
        T = house_standards.get("typography")
        res = []
        for s in spec["samples"]:
            res += check_sample(s, kit, a.root, T, base)
    except Exception as e:  # noqa: BLE001
        print(f"caption_typography: bad input: {e}"); return 2
    bad = [x for x in res if not x["ok"]]
    for x in res:
        print(("PASS " if x["ok"] else "FAIL ") + f"{x['sample']} {x['check']}" + (f" [{x['run']}]" if x["run"] else "") + f": {x['note']}")
    if a.report:
        json.dump(res, open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"caption_typography: {'FAIL' if bad else 'PASS'} ({len(bad)} of {len(res)} failed)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
