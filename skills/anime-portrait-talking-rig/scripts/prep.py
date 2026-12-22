#!/usr/bin/env python3
"""Make the rig layers ONCE from a portrait: figure alpha, background plate, clean-lip plate, eye masks and geometry.
Assumes a front-facing bust on a flat, light, warm background (colour thresholds below); tune them for other art.
Usage: python3 prep.py portrait.json art.jpg OUT_DIR"""
import sys, os, json, numpy as np, cv2
P = json.load(open(sys.argv[1])); SRC = sys.argv[2]; OUT = sys.argv[3]
G = P['prep']
os.makedirs(OUT, exist_ok=True)
img = cv2.imread(SRC)  # BGR
H, W = img.shape[:2]
lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)

# --- figure mask: distance from a smooth background model (bg is a soft light gradient)
bb = G['bg_border_px']
border = np.zeros((H, W), bool); border[:, :bb['left']] = True; border[:, -bb['right']:] = True; border[:bb['top'], :] = True
ys, xs = np.nonzero(border)
A = np.stack([np.ones_like(xs), xs / W, ys / H, (xs / W) ** 2, (ys / H) ** 2, xs * ys / (W * H)], 1).astype(np.float32)
coef = [np.linalg.lstsq(A, lab[ys, xs, c], rcond=None)[0] for c in range(3)]
YY, XX = np.mgrid[0:H, 0:W]
AA = np.stack([np.ones_like(XX), XX / W, YY / H, (XX / W) ** 2, (YY / H) ** 2, XX * YY / (W * H)], -1).astype(np.float32)
bgm = np.stack([AA @ c for c in coef], -1)
hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.float32)
Bc, Gc, Rc = [img[:, :, i].astype(np.float32) for i in range(3)]
isbg = (Rc - Bc > 18) & (hsv[:, :, 1] < 0.29 * 255) & (hsv[:, :, 2] > 0.70 * 255)   # light warm background; tune per art
m = (~isbg).astype(np.uint8)
m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
n, lbl, st, _ = cv2.connectedComponentsWithStats(m)
big = 1 + np.argmax(st[1:, cv2.CC_STAT_AREA]); m = (lbl == big).astype(np.uint8)
ff = m.copy(); h2 = np.zeros((H + 2, W + 2), np.uint8); cv2.floodFill(ff, h2, (0, 0), 1)   # fill holes
m = m | (1 - ff)
m = m | ((~isbg).astype(np.uint8) & cv2.dilate(m, np.ones((31, 31), np.uint8)))            # keep hair-tip specks
cv2.imwrite(f'{OUT}/figure_mask.png', m * 255)
alpha = cv2.GaussianBlur(cv2.dilate(m, np.ones((3, 3), np.uint8)).astype(np.float32), (0, 0), 1.2)
np.save(f'{OUT}/alpha.npy', alpha.astype(np.float32))
# --- background plate: multi-scale normalised convolution from real background pixels (no halo when the head moves)
bgw = cv2.erode(isbg.astype(np.uint8) & (1 - m), np.ones((7, 7), np.uint8)).astype(np.float32)
fimg = img.astype(np.float32)
plate = np.zeros_like(fimg); done = np.zeros((H, W), np.float32)
for sg in (6, 15, 40, 120, 400):
    num = cv2.GaussianBlur(fimg * bgw[..., None], (0, 0), sg); den = cv2.GaussianBlur(bgw, (0, 0), sg)
    ok = ((den > 0.15) | (sg == 400)) & (done == 0)
    plate[ok] = (num / np.maximum(den, 1e-6)[..., None])[ok]; done[ok] = 1
plate[bgw > 0] = fimg[bgw > 0]
plate = np.clip(plate, 0, 255).astype(np.uint8)
cv2.imwrite(f'{OUT}/bg_plate.png', plate)

# --- clean lip plate: remove the drawn lip line between the corners (inpaint a band from nearby skin)
lip_pts = np.array(G['lip_line'], np.float32)
band = np.zeros((H, W), np.uint8)
lx, ly = lip_pts[:, 0], lip_pts[:, 1]
for x in range(G['lip_band_x'][0], G['lip_band_x'][1]):
    yl = np.interp(x, lx, ly)
    band[int(np.floor(yl - 2.5)):int(np.ceil(yl + 6.5)), x] = 1
Rb, Bb = img[:, :, 2].astype(int), img[:, :, 0].astype(int)
corner = np.zeros((H, W), bool); corner[:, :G['beard_corner_x']] = True   # at the corner keep beard pixels (low R-B)
band[(corner & (Rb - Bb < 45))] = 0
R_, G_, B_ = [img[:, :, i].astype(np.float32) for i in (2, 1, 0)]
skin = ((R_ > 200) & (G_ > 150) & (R_ - B_ > 70)).astype(np.float32) * (1 - band)
fl = img.astype(np.float32)
num = cv2.GaussianBlur(fl * skin[..., None], (0, 0), 3.5); den = cv2.GaussianBlur(skin, (0, 0), 3.5)[..., None]
fill = num / np.maximum(den, 1e-4)
clean = img.copy(); bm = band > 0; clean[bm] = np.clip(fill[bm], 0, 255).astype(np.uint8)
np.save(f'{OUT}/lip_band.npy', band)
cr = G.get('corner_repaint')   # optional: a leftover line tick at one corner, repainted from a clean skin row below
if cr:
    for y in range(cr['y'][0], cr['y'][1]):
        for x in range(cr['x'][0], cr['x'][1]):
            if clean[y, x].astype(int).sum() < 330: clean[y, x] = clean[cr['src_row'], x]
cv2.imwrite(f'{OUT}/clean_lip.png', clean)

# --- eye geometry: non-skin pixels inside the eye boxes -> per-column top/bottom
eyes = {}
for name, (x0, y0, x1, y1) in G['eye_boxes'].items():
    roi = img[y0:y1, x0:x1].astype(int)
    r, b = roi[:, :, 2], roi[:, :, 0]
    em = ((r < 175) | (r - b < 60)).astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(em)
    big = 1 + np.argmax(st[1:, cv2.CC_STAT_AREA]); em = (lbl == big).astype(np.uint8)
    cols = {}
    for x in range(em.shape[1]):
        yy = np.nonzero(em[:, x])[0]
        if len(yy) >= 2: cols[x0 + x] = [int(y0 + yy.min()), int(y0 + yy.max())]
    eyes[name] = cols
    full = np.zeros((H, W), np.uint8); full[y0:y1, x0:x1] = em
    cv2.imwrite(f'{OUT}/eye_{name}.png', full * 255)
json.dump({'eyes': eyes, 'lip': lip_pts.tolist()}, open(f'{OUT}/geom.json', 'w'))
print('ok', {k: (min(v), max(v)) for k, v in eyes.items()})
