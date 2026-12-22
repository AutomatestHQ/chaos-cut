#!/usr/bin/env python3
"""Talking 2D portrait rig (CPU only: numpy + OpenCV + ffmpeg). Generalised from a tested recipe.
All portrait-specific geometry lives in a portrait config JSON (see templates/portrait.example.json); measure it once per portrait.
 1. art: a one-time x4 upscale of the portrait (scripts/upscale_x4.py) is sampled down (INTER_AREA) into the square crop; the drawn lip
    line is erased and redrawn as a parametric mouth that matches the art's line weight.
 2. head: default --motion tilt = gentle 2D tilt + nod about the chin (the owner-approved default).
    --motion yaw = 2.5D depth-warp turns (owner REJECTED this on the reference test; opt-in only).
 3. expressions: smile / see (raised brow) / focus / neutral, spring-blended from an expression timeline JSON; distinct F/V shape.
Usage: python3 render.py --portrait portrait.json --orig art.jpg --src art_x4.png --assets ASSETS_DIR \
         --wav voice48k.wav --cues mouth.json --words words.json --expr expressions.json --out out.mp4"""
import argparse, json, shutil, subprocess, wave, math, os, sys, re
import numpy as np, cv2
import multiprocessing as mp
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts")); import house_standards  # house numbers, no literals
HERE = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser()
ap.add_argument('--wav', required=True); ap.add_argument('--cues', required=True); ap.add_argument('--out', required=True)
ap.add_argument('--words', default='', help='faster-whisper word timings json [{w,s,e}] for phrase cues')
ap.add_argument('--expr', required=True, help='expression timeline json (templates/expressions.example.json)')
ap.add_argument('--portrait', required=True, help='portrait geometry config json (templates/portrait.example.json)')
ap.add_argument('--assets', required=True, help='layer dir written by prep.py')
ap.add_argument('--orig', required=True, help='original portrait image')
ap.add_argument('--src', required=True, help='x4 upscale of --orig (scripts/upscale_x4.py)')
ap.add_argument('--fps', type=int, default=60); ap.add_argument('--size', type=int, default=1080)
ap.add_argument('--crop', default='', help='x,y,size in source px; default: portrait config crop'); ap.add_argument('--head', type=float, default=0.4); ap.add_argument('--tail', type=float, default=0.5)
ap.add_argument('--blinks', default='auto', help='auto or comma list of audio-time seconds'); ap.add_argument('--glances', default='', help='t:gx:gy,... (place them in pauses)')
ap.add_argument('--glints', default='', help='comma list of seconds, or none'); ap.add_argument('--brows', default='auto'); ap.add_argument('--frames', default='')
ap.add_argument('--workers', type=int, default=7); ap.add_argument('--seed', type=int, default=7)
ap.add_argument('--motion', choices=('tilt', 'yaw'), default='tilt', help='tilt: gentle 2D tilt + nod (default); yaw: 2.5D depth-warp turns (opt-in)')
ap.add_argument('--no-expr', action='store_true'); ap.add_argument('--yaw-scale', type=float, default=1.0)
ap.add_argument('--force-pose', default='', help='yaw,pitch,roll (deg) constant, for QA stills'); ap.add_argument('--force-expr', default='', help='smile:1,see:1,focus:1')
ap.add_argument('--force-shape', default='', help='mouth code for QA stills')
a = ap.parse_args()
USE_YAW = a.motion == 'yaw'
P = json.load(open(a.portrait))
def g(path):
    v = P
    for k in path.split('.'): v = v[k]
    return v
if not a.crop: a.crop = ','.join(str(int(v)) for v in g('crop'))
cv2.setNumThreads(1)
rng = np.random.default_rng(a.seed)
SZ = a.size; OX, OY, CS = [int(v) for v in a.crop.split(',')]; K = SZ / CS; FPS = a.fps
KS = K / 1.9  # line/glint widths were tuned at a zoom of about 1.93
def smooth(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1); return t * t * (3 - 2 * t)
def odd(v): v = int(round(v)); return v + 1 - v % 2

# =============================================================== layers
A = a.assets
orig = cv2.imread(a.orig); H0, W0 = orig.shape[:2]
x4 = cv2.imread(a.src); assert x4.shape[0] == 4 * H0, 'x4 image must be 4x the original'
base_u = cv2.resize(x4[OY * 4:(OY + CS) * 4, OX * 4:(OX + CS) * 4], (SZ, SZ), interpolation=cv2.INTER_AREA); del x4
plate_s = cv2.imread(f'{A}/bg_plate.png'); alpha_s = np.load(f'{A}/alpha.npy')
MA = np.float32([[K, 0, -OX * K], [0, K, -OY * K]])
def up(img, interp=cv2.INTER_LANCZOS4): return cv2.warpAffine(img, MA, (SZ, SZ), flags=interp, borderMode=cv2.BORDER_REPLICATE)
def U(x, y): return (x - OX) * K, (y - OY) * K
plate_u = up(plate_s, cv2.INTER_CUBIC).astype(np.float32)
alpha_u = np.clip((np.clip(up(alpha_s, cv2.INTER_CUBIC), 0, 1) - 0.5) * 1.5 + 0.5, 0, 1).astype(np.float32)
GXI, GYI = np.meshgrid(np.arange(SZ, dtype=np.float32), np.arange(SZ, dtype=np.float32))
SXF = OX + GXI / K; SYF = OY + GYI / K  # source coords of every output pixel
bf = base_u.astype(np.float32); gsum = base_u.astype(int).sum(-1)
def normfill(img_f, valid, sigmas):
    out = np.zeros_like(img_f); done = np.zeros(valid.shape, bool)
    for sg in sigmas:
        num = cv2.GaussianBlur(img_f * valid[..., None], (0, 0), sg); den = cv2.GaussianBlur(valid, (0, 0), sg)
        ok = (den > 0.12) & ~done; out[ok] = (num / np.maximum(den, 1e-6)[..., None])[ok]; done |= ok
    return out

# re-traced lip line on the x4 art (source px)
LIP = np.array(g('mouth.lip_line'), np.float64)  # lip line traced on the x4 art (source px)
LX, LY = LIP[:, 0], LIP[:, 1]; XL0, XR0 = [float(v) for v in g('mouth.corners_x')]; CXs = float(g('mouth.center_x'))
def lip_y(x): return np.interp(x, LX, LY)
# ---- clean-lip plate: erase the drawn line between the corners, fill from nearby skin (output space)
lyF = lip_y(SXF); dl = SYF - lyF
band = (SXF > g('mouth.erase_band_x')[0]) & (SXF < g('mouth.erase_band_x')[1]) & (dl > -3.8) & (dl < 4.8)  # line + the pink lip tones above/below it
skin = ((bf[..., 2] - bf[..., 0]) > 55) & (gsum > 380)
fillc = normfill(bf, (skin & ~cv2.dilate(band.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)).astype(np.float32), [2 * K, 5 * K, 12 * K])
keep = (gsum < 250) & ((SXF < g('mouth.keep_outside_x')[0]) | (SXF > g('mouth.keep_outside_x')[1]) | (np.abs(dl) > 2.2))  # beard / moustache hairs stay, only the line goes
bm = (band & ~keep).astype(np.float32); bm = np.maximum(bm, cv2.GaussianBlur(bm, (0, 0), 0.7))[..., None]
clean_u = np.clip(bf * (1 - bm) + fillc * bm, 0, 255).astype(np.uint8)
# ---- hair layer (dark pixels above the brows) + under plate with the hair edge band filled (output space)
dark = ((gsum < 330) & (SYF < g('hair.max_y')) & (alpha_u > 0.5)).astype(np.uint8)
dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((odd(5 * K), odd(5 * K)), np.uint8))
hm = cv2.dilate(dark, np.ones((odd(2 * K), odd(2 * K)), np.uint8))
hs_u = (cv2.GaussianBlur(hm.astype(np.float32), (0, 0), 0.6 * K) * (1 - smooth(*g('hair.fade_y'), SYF))).astype(np.float32)
dfull = cv2.dilate((gsum < 330).astype(np.uint8), np.ones((odd(2 * K),) * 2, np.uint8)) | hm
dist = cv2.distanceTransform(dfull, cv2.DIST_L2, 3); hband = (hm > 0) & (dist < 7 * K) & (SYF < g('hair.edge_band_max_y'))
hfill = normfill(bf, (1 - dfull).astype(np.float32) * (alpha_u > 0).astype(np.float32), [2.5 * K, 6 * K, 14 * K])
under_u = clean_u.copy(); under_u[hband] = np.clip(hfill[hband], 0, 255).astype(np.uint8)
hairPM = np.dstack([bf * hs_u[..., None], hs_u]).astype(np.float32)
# ---- torso (shirt) mask in source space: grey, low chroma, below the chin
Bo, Go, Ro = [orig[:, :, i].astype(np.float32) for i in range(3)]
ysg = np.arange(H0, dtype=np.float32)[:, None] * np.ones((1, W0), np.float32); xsg = np.ones((H0, 1), np.float32) * np.arange(W0, dtype=np.float32)[None]
shirt = ((alpha_s > 0.5) & (Ro - Bo < 22) & (Ro + Go + Bo > 260) & (ysg > g('torso.shirt_min_y'))).astype(np.uint8)
shirt = cv2.morphologyEx(cv2.morphologyEx(shirt, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)), cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
shirt = shirt | ((alpha_s > 0.5) & (ysg > g('torso.shirt_full_y'))).astype(np.uint8)
S_s = cv2.GaussianBlur(shirt.astype(np.float32), (0, 0), 3.0)

# =============================================================== audio, cues, tracks
with wave.open(a.wav) as wf:
    sr = wf.getframerate(); n = wf.getnframes(); ch = wf.getnchannels()
    audio = np.frombuffer(wf.readframes(n), np.int16).astype(np.float32).reshape(-1, ch).mean(1) / 32768
dur = n / sr; T = a.head + dur + a.tail; NF = int(round(T * FPS))
hop = sr // 100; win = sr // 40
rms = np.array([np.sqrt(np.mean(audio[i:i + win] ** 2) + 1e-12) for i in range(0, len(audio), hop)])
db = 20 * np.log10(rms + 1e-9); dbn = np.clip((db - (db.max() - 40)) / 40, 0, 1); silent = db < db.max() - 38
def interp100(arr, t): return float(np.interp(t * 100.0, np.arange(len(arr)), arr, left=0.0, right=0.0))
KEYS = ['D', 'hw', 'rnd', 'tu', 'tl', 'tg', 'tup', 'fv', 'ring']
SH = {
 'X': dict(D=0.0,  hw=1.00, rnd=0.0, tu=0, tl=0, tg=0.0, tup=0, fv=0, ring=0.0),
 'A': dict(D=0.0,  hw=0.95, rnd=0.0, tu=0, tl=0, tg=0.0, tup=0, fv=0, ring=0.0),
 'B': dict(D=6.5,  hw=0.93, rnd=0.1, tu=1, tl=1, tg=0.0, tup=0, fv=0, ring=0.0),
 'C': dict(D=12.0, hw=0.90, rnd=0.35, tu=1, tl=0, tg=0.6, tup=0, fv=0, ring=0.0),
 'D': dict(D=17.0, hw=0.94, rnd=0.45, tu=1, tl=0, tg=1.0, tup=0, fv=0, ring=0.0),
 'E': dict(D=12.5, hw=0.60, rnd=0.85, tu=0.3, tl=0, tg=0.5, tup=0, fv=0, ring=1.3),
 'F': dict(D=9.5,  hw=0.38, rnd=1.0, tu=0, tl=0, tg=0.0, tup=0, fv=0, ring=2.7),
 'G': dict(D=3.5,  hw=0.84, rnd=0.20, tu=0, tl=0, tg=0.0, tup=0, fv=1, ring=0.0),
 'H': dict(D=11.0, hw=0.86, rnd=0.35, tu=1, tl=0, tg=1.0, tup=1, fv=0, ring=0.0),
}
CODES = 'XABCDEFGH'; TAB = np.array([[SH[c][k] for k in KEYS] for c in CODES], np.float64)
def build_mouth_track():
    cues = json.load(open(a.cues))['mouthCues']
    dt = 0.001; t0 = -a.head - 0.3; N = int((dur + a.tail + 0.6 + a.head) / dt)
    code = np.zeros(N, np.int8)
    for c in cues: code[max(0, int((c['start'] - t0) / dt)):int((c['end'] - t0) / dt)] = CODES.index(c['value'])
    runs = []; s = 0
    for i in range(1, N + 1):
        if i == N or code[i] != code[s]: runs.append((s, i, code[s])); s = i
    MINH = 95
    for (s0, e0, cd) in runs:
        if CODES[cd] in 'CDEFH' and e0 - s0 < MINH:
            ex = MINH - (e0 - s0); b = int(ex * 0.6); f = ex - b
            for rng_ in (range(max(0, s0 - b), s0), range(e0, min(N, e0 + f))):
                for i in rng_:
                    if CODES[code[i]] != 'A': code[i] = cd
    for i in range(N):
        tm = t0 + i * dt
        if tm < 0 or tm >= dur: code[i] = 0; continue
        j = int(tm * 100); j0, j1 = max(0, j - 6), min(len(silent), j + 7)
        if silent[j0:j1].all(): code[i] = 0
    FS = 960; n = int((a.head + dur + a.tail) * FS) + 1; out = np.zeros((n, len(KEYS))); x = TAB[0].copy(); v = np.zeros(len(KEYS)); h = 1.0 / FS
    for i in range(n):
        tm = -a.head + i * h
        tgt = TAB[code[min(N - 1, max(0, int((tm + 0.03 - t0) / dt)))]]
        w = np.where(tgt < x, 105.0, 78.0)
        v += (w * w * (tgt - x) - 2 * w * v) * h; x = x + v * h; out[i] = x
    return out, FS
MOUTH, MFS = build_mouth_track()
def mouth_at(t):
    if a.force_shape: return dict(SH[a.force_shape])
    f = (t + a.head) * MFS; i = min(max(f, 0), len(MOUTH) - 1.001); i0 = int(i); w = i - i0
    row = MOUTH[i0] * (1 - w) + MOUTH[i0 + 1] * w
    p = {k: float(row[j]) for j, k in enumerate(KEYS)}; p['D'] *= 0.85 + 0.25 * interp100(dbn, t)
    return p
def spring_track(target_fn, w, zeta=1.0, FS=240, x0=0.0):
    n = int((a.head + dur + a.tail) * FS) + 1; out = np.zeros(n); x = x0; v = 0.0; h = 1.0 / FS
    for i in range(n):
        tg = target_fn(-a.head + i * h); v += (w * w * (tg - x) - 2 * zeta * w * v) * h; x += v * h; out[i] = x
    return out, FS
def at(track, t):
    arr, FS = track; f = min(max((t + a.head) * FS, 0), len(arr) - 1.001); i = int(f); w = f - i
    return float(arr[i] * (1 - w) + arr[i + 1] * w)
envs = np.convolve(dbn, np.ones(25) / 25, 'same'); ENV = spring_track(lambda t: interp100(envs, t), 9.0)
if a.brows == 'auto':
    sm = np.convolve(dbn, np.ones(15) / 15, 'same'); cand = []
    for i in np.argsort(-sm):
        if sm[i] < 0.55: break
        if all(abs(i - c) > 160 for c in cand): cand.append(int(i))
    BR_T = sorted(c / 100 - 0.1 for c in cand)
elif a.brows == 'none': BR_T = []
else: BR_T = [float(v) for v in a.brows.split(',')]
def pulse(t, ts, pre=0.08, post=0.30): return 1.0 if any(b - pre <= t <= b + post for b in ts) else 0.0
BROW = spring_track(lambda t: pulse(t, BR_T), 34.0)
LIFT = spring_track(lambda t: pulse(t, BR_T, 0.05, 0.35), 11.0)

# ---- expression / head timeline (phrases -> times through the word timings)
EX = json.load(open(a.expr)); WORDS = json.load(open(a.words)) if a.words and os.path.exists(a.words) else []
def norm(w): return re.sub(r"[^a-z0-9']", '', w.lower())
WN = [norm(w['w']) for w in WORDS]
def resolve(c):
    if 'start' in c and 'end' in c: return float(c['start']), float(c['end'])
    toks = [norm(w) for w in c['text'].split()]; toks = [t for t in toks if t]
    for i in range(len(WN) - len(toks) + 1):
        if WN[i:i + len(toks)] == toks: return WORDS[i]['s'], WORDS[i + len(toks) - 1]['e']
    raise SystemExit(f'phrase not found in word timings: {c["text"]!r} (give start/end instead)')
EXPRS = ['smile', 'see', 'focus']
XWIN = {k: [] for k in EXPRS}
for c in EX.get('cues', []):
    s, e = resolve(c); XWIN[c['expr']].append((s - c.get('lead', 0.2), e + c.get('hold', 0.25), c.get('amount', 1.0)))
def xtgt(k, t): return max([amt for (s, e, amt) in XWIN[k] if s <= t <= e] + [0.0])
FX = {}
for k in a.force_expr.split(','):
    if k: kk, vv = k.split(':'); FX[kk] = float(vv)
XTR = {k: spring_track(lambda t, k=k: xtgt(k, t), EX.get('spring_w', 9.0), 1.0, x0=xtgt(k, -a.head)) for k in EXPRS}  # start settled
def expr_at(t):
    if a.no_expr: return {k: 0.0 for k in EXPRS}
    if a.force_expr: return {k: FX.get(k, 0.0) for k in EXPRS}
    return {k: at(XTR[k], t) for k in EXPRS}
HEADC = [(resolve(c)[0], c) for c in EX.get('head', [])]
SPEECH_END = WORDS[-1]['e'] if WORDS else dur
def head_tgt(t):
    yaw = pit = 0.0
    for (s, c) in HEADC:
        if t >= s - EX.get('turn_lead', 0.15): yaw, pit = c.get('yaw', 0.0), c.get('pitch', 0.0)
    if t > SPEECH_END + 0.15: yaw, pit = EX.get('end', {}).get('yaw', 0.0), EX.get('end', {}).get('pitch', 0.0)
    return yaw, pit
NOD_T = sorted(set([round(b + 0.05, 3) for b in BR_T] + [WORDS[i]['s'] for i, w in enumerate(WN) if w in [norm(x) for x in EX.get('nods', [])]]))
PAUSE = spring_track(lambda t: 1.0 if (t < 0 or t > dur or silent[max(0, int(t * 100) - 8):int(t * 100) + 9].all()) else 0.0, 4.0)
def yaw_raw(t):
    d = (0.45 + 1.1 * at(PAUSE, t)) * (math.sin(2 * math.pi * t / 4.1 + 0.7) + 0.4 * math.sin(2 * math.pi * t / 1.9))
    return a.yaw_scale * head_tgt(t)[0] + d
def pitch_raw(t):
    nod = 2.4 if any(b - 0.02 <= t <= b + 0.13 for b in NOD_T) else 0.0
    return head_tgt(t)[1] + nod + (0.3 + 0.6 * at(PAUSE, t)) * math.sin(2 * math.pi * t / 3.3 + 1.1)
YAW = spring_track(yaw_raw, 7.0, 0.92); PITCH = spring_track(pitch_raw, 13.0, 0.68)
ROLL = spring_track(lambda t: 0.55 * math.sin(2 * math.pi * t / 5.3 + 0.4) + 0.22 * math.sin(2 * math.pi * t / 2.3 + 1.3) + 0.07 * at(YAW, t), 20.0)
NOD = spring_track(lambda t: 0.25 * math.sin(2 * math.pi * t / 3.1) + 0.8 * at(ENV, t) + 0.3 * at(BROW, t), 30.0)
HYAW = spring_track(lambda t: at(YAW, t), 9.0, 0.55); HPIT = spring_track(lambda t: at(PITCH, t), 10.0, 0.55)
HROLL = spring_track(lambda t: at(ROLL, t), 8.0, 0.5); HNOD = spring_track(lambda t: at(NOD, t), 9.0, 0.5)
# default tilt + nod tracks (owner-approved amplitude and timing)
def head_raw_tilt(t):
    return (0.85 * math.sin(2 * math.pi * t / 5.3 + 0.4) + 0.35 * math.sin(2 * math.pi * t / 2.3 + 1.3),
            0.4 * math.sin(2 * math.pi * t / 3.1))
ANG = spring_track(lambda t: head_raw_tilt(t)[0] + 0.25 * at(ENV, t), 30.0)
NOD2 = spring_track(lambda t: head_raw_tilt(t)[1] + 1.3 * at(ENV, t) + 0.5 * at(BROW, t), 30.0)
HANG = spring_track(lambda t: at(ANG, t), 8.0, 0.5); HNOD2 = spring_track(lambda t: at(NOD2, t), 9.0, 0.5)
GL = [tuple(float(q) for q in g.split(':')) for g in a.glances.split(',') if g]
def gaze_tgt(t, k):
    cur = (0.0, 0.0)
    for (tg, gx, gy) in GL:
        if t >= tg: cur = (gx, gy)
    return cur[k]
GAZEX = spring_track(lambda t: gaze_tgt(t, 0) - (0.07 * at(YAW, t) if USE_YAW else 0.0), 52.0, 0.85); GAZEY = spring_track(lambda t: gaze_tgt(t, 1), 52.0, 0.85)
def blink_val(t):
    for b in BL:
        d = t - b
        if 0 <= d < 0.075: u = d / 0.075; return u * u * (3 - 2 * u)
        if 0.075 <= d < 0.115: return 1.0
        if 0.115 <= d < 0.245: u = (d - 0.115) / 0.13; return 1 - u * u * (3 - 2 * u)
    return 0.0
if a.blinks == 'auto':
    BL, t_ = [], 1.2 + rng.uniform(0, 0.8)
    while t_ < dur + a.tail - 0.3: BL.append(t_); t_ += rng.uniform(3.0, 5.0)
else: BL = [float(v) for v in a.blinks.split(',') if v]
GLINTS = [] if a.glints == 'none' else [float(v) for v in a.glints.split(',') if v]

# =============================================================== head depth rig (half-res grid)
HR = SZ // 2
ui = (np.arange(HR, dtype=np.float32) * 2 + 0.5); UX, UY = np.meshgrid(ui, ui)
SXs = OX + UX / K; SYs = OY + UY / K
(XC, YC), (RX, RY) = [float(v) for v in g('head.center')], [float(v) for v in g('head.radii')]; RZ = 0.75 * RX; YP = float(g('head.pitch_axis_y'))
S_h = cv2.remap(S_s, SXs.astype(np.float32), SYs.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
qd = 1 - ((SXs - XC) / RX) ** 2 - ((SYs - YC) / RY) ** 2
neck = 1 - smooth(*g('head.neck_fade_y'), SYs)
hairf = 0.55 + 0.45 * smooth(*g('head.hair_depth_fade_y'), SYs)
Z = RZ * np.clip(qd, 0, 1) * hairf
Z = Z + 22.0 * np.exp(-(((SXs - g('head.nose')[0]) / 15.0) ** 2 + ((SYs - g('head.nose')[1]) / 24.0) ** 2))          # nose
_gx_, _gy_ = g('head.glasses_relief.x'), g('head.glasses_relief.y')
gl = smooth(_gx_[0], _gx_[1], SXs) * smooth(_gx_[3], _gx_[2], SXs) * smooth(_gy_[0], _gy_[1], SYs) * smooth(_gy_[3], _gy_[2], SYs)
Z = Z + 9.0 * cv2.GaussianBlur(gl.astype(np.float32), (0, 0), 6.0 * K / 2) * np.clip(qd * 3, 0, 1)  # glasses sit in front
Z = (Z * (1 - S_h) * neck).astype(np.float32)
MH = (np.clip(qd * 4, 0, 1) * (1 - S_h) * neck).astype(np.float32)
_rc, _rr = g('head.rigid.center'), g('head.rigid.radii')
rr = np.sqrt(((SXs - _rc[0]) / _rr[0]) ** 2 + ((SYs - _rc[1]) / _rr[1]) ** 2)
WR = ((1 - smooth(1.0, 1.42, rr)) * (1 - S_h) * (1 - smooth(*g('head.rigid.fade_y'), SYs))).astype(np.float32)   # rigid part (roll / nod)
_tr = g('head.torso_weight_radii')
rrt = np.sqrt(((SXs - _rc[0]) / _tr[0]) ** 2 + ((SYs - _rc[1]) / _tr[1]) ** 2); WT = smooth(1.05, 1.45, rrt).astype(np.float32)
PIVX, PIVY = [float(v) for v in g('head.yaw_pivot')]
def field(yaw, pit, roll, nod, br, lift):
    """backward map (output -> rest image) for the given pose; angles in degrees, nod/lift in src px."""
    ty, tp, tr = math.radians(yaw), math.radians(pit), math.radians(roll)
    X, Y = SXs, SYs
    dx = MH * (X - XC) * (math.cos(ty) - 1) + Z * math.sin(ty)
    dy = MH * (Y - YP) * (math.cos(tp) - 1) + Z * math.sin(tp) * 0.85
    th = tr * WR; c, s = np.cos(th), np.sin(th); rx, ry = X - PIVX, Y - PIVY
    dx = dx + (c - 1) * rx - s * ry; dy = dy + s * rx + (c - 1) * ry
    dy = dy + nod * WR - lift * WT - (OY + CS - Y) * br * (0.3 + 0.7 * WT)
    DX = (dx * K).astype(np.float32); DY = (dy * K).astype(np.float32)
    sx, sy = UX.copy(), UY.copy()
    for _ in range(5):  # fixed point: s = p - d(s)
        gx = ((sx - 0.5) / 2).astype(np.float32); gy = ((sy - 0.5) / 2).astype(np.float32)
        sx = UX - cv2.remap(DX, gx, gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        sy = UY - cv2.remap(DY, gx, gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    mx = cv2.resize(sx - UX, (SZ, SZ), interpolation=cv2.INTER_LINEAR) + GXI
    my = cv2.resize(sy - UY, (SZ, SZ), interpolation=cv2.INTER_LINEAR) + GYI
    return mx.astype(np.float32), my.astype(np.float32)

# default motion: rigid 2D rotation about the chin pivot (head.tilt_pivot). ang in degrees, nod/lift in src px; maps in output px.
HW_tilt = (1 - smooth(1.0, 1.42, rr)).astype(np.float32)
PIVX2, PIVY2 = (g('head.tilt_pivot')[0] - OX) * K, (g('head.tilt_pivot')[1] - OY) * K
def field_tilt(ang, nod, br, lift):
    th = math.radians(ang) * HW_tilt; c, s = np.cos(th), np.sin(th)
    rx, ry = UX - PIVX2, UY - PIVY2
    dx = (c - 1) * rx - s * ry; dy = s * rx + (c - 1) * ry
    dy = dy + nod * K * HW_tilt - lift * K * WT - (SZ - UY) * br * (0.3 + 0.7 * WT)
    mx = cv2.resize(UX - dx, (SZ, SZ), interpolation=cv2.INTER_LINEAR)
    my = cv2.resize(UY - dy, (SZ, SZ), interpolation=cv2.INTER_LINEAR)
    return (mx - cv2.resize(UX, (SZ, SZ), interpolation=cv2.INTER_LINEAR) + GXI).astype(np.float32), \
           (my - cv2.resize(UY, (SZ, SZ), interpolation=cv2.INTER_LINEAR) + GYI).astype(np.float32)

# =============================================================== mouth drawing
RS0x, RS1x, RS0y = [float(v) for v in g('mouth.region')]
ru0x, ru1x = int(max(0, math.floor((RS0x - OX) * K))), int(min(SZ, math.ceil((RS1x - OX) * K)))
ru0y, ru1y = int(max(0, math.floor((RS0y - OY) * K))), SZ
ug, vg = np.meshgrid(np.arange(ru0x, ru1x, dtype=np.float32), np.arange(ru0y, ru1y, dtype=np.float32))
xs_g = OX + ug / K; ys_g = OY + vg / K
PXs0, PYs0, PWs, PHs = [float(v) for v in g('mouth.patch')]
px0, py0 = int((PXs0 - OX) * K), int((PYs0 - OY) * K); pw, ph = int(PWs * K), int(PHs * K); SS = 4
def bump(u, rnd):
    u = np.clip(u, 0, 1); smile = np.clip(np.sin(np.pi * u), 0, 1) ** 1.25; oval = np.sqrt(np.clip(1 - (2 * u - 1) ** 2, 0, 1))
    return (1 - rnd) * smile + rnd * oval
INK = (16, 16, 24); INTERIOR = (36, 24, 70); TONGUE = (104, 100, 200); LIPC = (82, 104, 186); TEETH = (240, 245, 250); SHADE = (100, 148, 214)
LOWINK = (34, 40, 74)
def PP(x, y): return np.stack([((x - OX) * K - px0) * SS, ((y - OY) * K - py0) * SS], 1)
def poly_i(pts): return np.round(np.asarray(pts) * 16).astype(np.int32)
def fill_poly(img, pts, col): cv2.fillPoly(img, [poly_i(pts)], col, cv2.LINE_AA, 4)
def ribbon(pts, wsrc, col, img, taper=True, prof=None):
    pts = np.asarray(pts, np.float64); g = np.gradient(pts, axis=0); nrm = np.stack([-g[:, 1], g[:, 0]], 1); nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
    f = np.linspace(0, 1, len(pts))
    if prof is not None: wd = prof * K * SS
    else: wd = wsrc * K * SS * ((0.45 + 0.55 * np.sin(np.pi * f) ** 0.6) if taper else np.ones_like(f))
    p1 = pts + nrm * wd[:, None] / 2; p2 = pts - nrm * wd[:, None] / 2
    fill_poly(img, np.concatenate([p1, p2[::-1]]), col)
def lipline_prof(n, extra=0.0):
    f = np.linspace(0, 1, n); return 0.95 + extra + 1.2 * (1 - np.sin(np.pi * f)) ** 1.6  # heavier at the corners, like the x4 art
def blend_layer(big, alpha, fn):
    if alpha <= 0.01: return
    ov = big.copy(); fn(ov); big[:] = cv2.addWeighted(ov, min(alpha, 1.0), big, 1 - min(alpha, 1.0), 0)
def draw_fv(big, xs, ys, uu, amt):
    """F/V: upper lip lifts off the upper teeth, lower lip rolls in and up under them (no dark gap, flat lower outline)."""
    bb = bump(uu, 0.15); kk = (uu > 0.05) & (uu < 0.95)
    topf = ys - 2.2 * bb; tb = ys + 0.9 * bb; lb = ys + 5.4 * bb - 1.1 * np.sin(np.pi * uu) ** 2
    ov = big.copy()
    fill_poly(ov, np.concatenate([PP(xs[kk], tb[kk] - 0.3), PP(xs[kk], lb[kk] + 0.5)[::-1]]), (108, 128, 222))   # tucked lower lip
    k3 = (uu > 0.25) & (uu < 0.75)
    blend_layer(ov, 0.55, lambda im: ribbon(PP(xs[k3], (tb[k3] + lb[k3]) / 2 - 0.2), 1.3, (156, 176, 240), im))     # lip highlight
    k2 = (uu > 0.10) & (uu < 0.90)
    fill_poly(ov, np.concatenate([PP(xs[k2], topf[k2] + 0.4), PP(xs[k2], tb[k2])[::-1]]), TEETH)              # upper teeth
    for xt in (CXs - 13, CXs - 4.5, CXs + 4.5, CXs + 13):
        yt0, yt1 = float(np.interp(xt, xs, topf)) + 0.9, float(np.interp(xt, xs, tb)) - 0.2
        if yt1 - yt0 > 0.8: ribbon(PP(np.array([xt, xt]), np.array([yt0, yt1])), 0.4, (200, 208, 222), ov, False)
    ribbon(PP(xs[k2], tb[k2]), 0.6, (60, 70, 130), ov, False)                                                    # teeth / lip contact
    ribbon(PP(xs[kk], lb[kk] + 0.6), 0.9, (44, 52, 100), ov, False)                                              # rolled-lip crease (flat)
    ribbon(PP(xs, topf), 0, INK, ov, prof=lipline_prof(len(xs), 0.1))                                            # raised upper lip outline
    big[:] = cv2.addWeighted(ov, float(min(amt, 1.0)), big, 1 - float(min(amt, 1.0)), 0)
def draw_face(img, p, smile=0.0):
    D = max(p['D'], 0.0); hw = float(np.clip(p['hw'] + 0.05 * smile, 0.3, 1.04)); rnd = float(np.clip(p['rnd'], 0, 1)); fv = float(np.clip(p['fv'], 0, 1))
    xl = CXs - (CXs - XL0) * hw; xr = CXs + (XR0 - CXs) * hw
    roi = clean_u[ru0y:ru1y, ru0x:ru1x].copy()
    yb = lip_y(xs_g); dlt = ys_g - yb
    u = (xs_g - xl) / (xr - xl); near = np.where((u > 0) & (u < 1), bump(u, rnd), 0)
    jaw = 1 - smooth(48, 118, np.abs(xs_g - CXs)); tt = smooth(0, 18, dlt)
    Fw = (near * (1 - tt) + jaw * tt) * (1 - smooth(*g('mouth.jaw_fade_y'), ys_g))
    dys = np.where(dlt > 0, D * Fw, 0); dys = np.minimum(dys, np.maximum(dlt + 1.0, 0))
    roi = cv2.remap(roi, ug - ru0x, (vg - ru0y - dys * K).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    pat = roi[py0 - ru0y:py0 - ru0y + ph, px0 - ru0x:px0 - ru0x + pw]
    big = cv2.resize(pat, (pw * SS, ph * SS), interpolation=cv2.INTER_CUBIC)
    xs = np.linspace(xl, xr, 110); uu = (xs - xl) / (xr - xl); bb = bump(uu, rnd)
    ys = lip_y(xs) - smile * 3.8 * np.abs(2 * uu - 1) ** 2.2 - smile * 0.5
    Dn = D * (1 - 0.85 * fv)
    upv = (0.22 + 0.33 * rnd) * Dn * bb; lo = (1 - 0.25 * rnd) * Dn * bb; gap = upv + lo
    top = ys - upv; bot = ys + lo
    if Dn > 0.12:
        poly = np.concatenate([PP(xs, top), PP(xs, bot)[::-1]])
        mask = np.zeros(big.shape[:2], np.uint8); fill_poly(mask, poly, 255)
        ring = p['ring']
        if ring > 0.25:
            r = int(ring * K * SS); ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
            mo = cv2.GaussianBlur(cv2.dilate(mask, ker), (0, 0), 0.8 * SS)
            ob = cv2.GaussianBlur(cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 2 * int(1.0 * K * SS) + 1,) * 2)), (0, 0), 0.6 * SS)
            amt = float(np.clip(ring / 1.5, 0, 1))
            oa = ((ob.astype(np.float32) - mo.astype(np.float32)).clip(0, 255) / 255 * 0.9 * amt)[..., None]
            big[:] = (big * (1 - oa) + np.array(INK, np.float32) * oa).astype(np.uint8)
            ma = (mo.astype(np.float32) / 255 * 0.95 * amt)[..., None]
            big[:] = (big * (1 - ma) + np.array(LIPC, np.float32) * ma).astype(np.uint8)
        inner = np.empty_like(big); inner[:] = INTERIOR
        if p['tg'] > 0.05:
            tcy = ys + lo - gap * (0.20 + 0.45 * p['tup']); cx_, cy_ = PP(np.array([CXs]), np.array([tcy[len(tcy) // 2]]))[0]
            trx = (xr - xl) * 0.30 * K * SS; try_ = max(2.0, gap.max() * 0.50 * p['tg']) * K * SS
            cv2.ellipse(inner, (int(cx_), int(cy_)), (int(trx), int(try_)), 0, 0, 360, TONGUE, -1, cv2.LINE_AA)
        k = (uu > 0.10) & (uu < 0.90)
        if p['tu'] > 0.03:
            th = np.minimum(3.6, gap * 0.46) * p['tu']
            fill_poly(inner, np.concatenate([PP(xs[k], top[k] - 1.5), PP(xs[k], top[k] + th[k])[::-1]]), TEETH)
        if p['tl'] > 0.03:
            th = np.minimum(3.3, gap * 0.40) * p['tl']; k2 = (uu > 0.16) & (uu < 0.84)
            fill_poly(inner, np.concatenate([PP(xs[k2], bot[k2] - th[k2]), PP(xs[k2], bot[k2] + 1.5)[::-1]]), (226, 234, 244))
        m3 = (cv2.GaussianBlur(mask, (0, 0), 0.5 * SS).astype(np.float32) / 255)[..., None]
        big[:] = (big * (1 - m3) + inner * m3).astype(np.uint8)
    ka = float(np.clip(Dn / 2.5, 0, 1))
    ks = (uu > 0.22) & (uu < 0.78)
    blend_layer(big, 0.45 * ka, lambda im: ribbon(PP(xs[ks], bot[ks] + 3.0), 2.2, SHADE, im))
    ribbon(PP(xs, top + 0.25 * (1 - ka)), 0, INK, big, prof=lipline_prof(len(xs), 0.25 * ka))
    blend_layer(big, ka, lambda im: ribbon(PP(xs, bot), 1.2, LOWINK, im))
    if fv > 0.02: draw_fv(big, xs, ys, uu, fv)
    pat[:] = cv2.resize(big, (pw, ph), interpolation=cv2.INTER_AREA)
    img[ru0y:ru1y, ru0x:ru1x] = roi

# =============================================================== eyes: masks, lids, squint, iris glance, glasses glint
em_s = {k: cv2.imread(f'{A}/eye_{k}.png', 0) for k in 'LR'}
em_u = {k: (up(em_s[k], cv2.INTER_LINEAR) > 127).astype(np.uint8) for k in 'LR'}
emask_d = cv2.dilate(em_u['L'] | em_u['R'], np.ones((3, 3), np.uint8))
_em = em_u['L'] | em_u['R']; _gray0 = cv2.cvtColor(base_u, cv2.COLOR_BGR2GRAY)
_frame_px = ((_gray0 < 150) & (cv2.dilate(_em, np.ones((7, 7), np.uint8)) == 0)).astype(np.uint8)
emask_f = ((cv2.dilate(_em, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13))) > 0) & (_frame_px == 0)).astype(np.uint8) | _em
_sk = ((bf[:, :, 2] > 195) & (bf[:, :, 2] - bf[:, :, 0] > 75) & (emask_d == 0)).astype(np.float32); _sk[:int((g('eyes.skin_rows_y')[0] - OY) * K)] = 0; _sk[int((g('eyes.skin_rows_y')[1] - OY) * K):] = 0
SKINF = cv2.GaussianBlur(bf * _sk[..., None], (0, 0), 5 * K) / np.maximum(cv2.GaussianBlur(_sk, (0, 0), 5 * K), 1e-4)[..., None]
EYE = {}
for k in 'LR':
    m = em_u[k]; ys_, xs_ = np.nonzero(m); x0, x1 = xs_.min(), xs_.max(); cols = np.arange(x0, x1 + 1)
    top_ = np.array([np.nonzero(m[:, x])[0].min() if m[:, x].any() else -1 for x in cols]); bot_ = np.array([np.nonzero(m[:, x])[0].max() if m[:, x].any() else -1 for x in cols])
    good = (bot_ - top_) >= 3 * K / 2; cols, top_, bot_ = cols[good], top_[good], bot_[good]
    g1 = cv2.getGaussianKernel(19, 3.5).ravel()
    def sm1(v): return np.convolve(np.pad(v.astype(np.float64), 9, mode='edge'), g1, 'valid')
    top_, bot_ = sm1(top_), sm1(bot_)   # mask edges are per-column steps; smooth curves draw clean lids
    yc = top_.mean() + 0.70 * (bot_.mean() - top_.mean()); closed = yc + 0.35 * (bot_ - bot_.mean())
    EYE[k] = dict(x0=int(cols.min()), x1=int(cols.max()) + 1, y0=int(top_.min()) - 6, y1=int(bot_.max()) + 8, cols=cols, top=top_.astype(np.float32), bot=bot_.astype(np.float32), closed=closed.astype(np.float32))
    bs = base_u.astype(int); R_, G_, B_ = bs[:, :, 2], bs[:, :, 1], bs[:, :, 0]
    ir = (m > 0) & (R_ > 85) & (R_ < 190) & (R_ - B_ > 30) & (G_ > 45) & (G_ < 140)
    yy_, xx_ = np.nonzero(ir); EYE[k]['iris'] = (float(xx_.mean()), float(yy_.mean())) if len(xx_) else ((x0 + x1) / 2, (top_.mean() + bot_.mean()) / 2)
def lid_line(img, E, lid, s_al, col, wmax, wmin):
    x0, x1, y0, y1 = E['x0'], E['x1'], E['y0'], E['y1']
    S2 = 4; ov = cv2.resize(img[y0 - 4:y1 + 4, x0 - 4:x1 + 4], None, fx=S2, fy=S2, interpolation=cv2.INTER_CUBIC); ok = np.nonzero(~np.isnan(lid))[0]
    pts = np.stack([(ok + 4) * S2 + S2 / 2, (lid[ok] - y0 + 4) * S2 + S2 / 2], 1); nn = len(pts)
    for i in range(nn - 1):
        fr = (i + 0.5) / nn; w = (wmin + wmax * math.sin(math.pi * fr) ** 0.5) * KS * S2
        cv2.line(ov, tuple(np.round(pts[i] * 16).astype(int)), tuple(np.round(pts[i + 1] * 16).astype(int)), col, max(1, int(round(w / 1.6))), cv2.LINE_AA, 4)
    ov = cv2.resize(ov, (x1 - x0 + 8, y1 - y0 + 8), interpolation=cv2.INTER_AREA)
    reg = img[y0 - 4:y1 + 4, x0 - 4:x1 + 4]; reg[:] = (reg * (1 - s_al) + ov * s_al).astype(np.uint8)
def draw_blink(img, s):
    if s <= 0.02: return
    for k, E in EYE.items():
        x0, x1, y0, y1 = E['x0'], E['x1'], E['y0'], E['y1']; cols = E['cols'] - x0
        lid = np.full(x1 - x0, np.nan, np.float32); lid[cols] = E['top'] + s * (E['closed'] - E['top'])
        lidf = np.where(np.isnan(lid), -1e6, lid)
        yy = np.arange(y0, y1, dtype=np.float32)[:, None]; f = np.clip(lidf[None, :] - yy + 0.5, 0, 1)
        f = np.maximum(f, float(np.clip((s - 0.78) / 0.22, 0, 1))) * (emask_f[y0:y1, x0:x1] > 0)
        roi = img[y0:y1, x0:x1].astype(np.float32); img[y0:y1, x0:x1] = np.clip(roi * (1 - f[..., None]) + SKINF[y0:y1, x0:x1] * f[..., None], 0, 255).astype(np.uint8)
        lid_line(img, E, lid, float(np.clip(s / 0.2, 0, 1)), (18, 20, 26), 2.8, 1.2)
def draw_squint(img, sq):
    """happy squint: the lower lid rises across the bottom of the eye (strongest under the iris)."""
    if sq <= 0.02: return
    for k, E in EYE.items():
        x0, x1, y0, y1 = E['x0'], E['x1'], E['y0'], E['y1']; cols = E['cols'] - x0
        fr = (E['cols'] - E['cols'].min()) / max(1, E['cols'].max() - E['cols'].min())
        lid = np.full(x1 - x0, np.nan, np.float32); lid[cols] = E['bot'] - sq * 0.18 * (E['bot'] - E['top']) * np.sin(np.pi * fr) ** 0.9 - 0.6 * K * sq
        lidf = np.where(np.isnan(lid), 1e6, lid)
        yy = np.arange(y0, y1, dtype=np.float32)[:, None]; f = np.clip(yy - lidf[None, :] + 0.5, 0, 1) * (emask_f[y0:y1, x0:x1] > 0)
        f = f * (yy <= (np.where(np.isnan(lid), -1, E['bot'].max()))[None, :] + 3)
        roi = img[y0:y1, x0:x1].astype(np.float32); img[y0:y1, x0:x1] = np.clip(roi * (1 - f[..., None]) + SKINF[y0:y1, x0:x1] * f[..., None], 0, 255).astype(np.uint8)
        lid_line(img, E, lid, float(np.clip(sq / 0.35, 0, 1)) * 0.6, (50, 64, 112), 0.8, 0.4)
def lid_lower(img, L):
    """focused look: the upper lash line slides down L src px, the eye white under it compresses (no second lash line)."""
    if L < 0.03: return
    for k, E in EYE.items():
        x0, x1, y0, y1 = E['x0'] - 6, E['x1'] + 6, E['y0'] - 8, E['y1']
        xx, yy = np.meshgrid(np.arange(x0, x1, dtype=np.float32), np.arange(y0, y1, dtype=np.float32))
        tcol = np.interp(xx[0], E['cols'], E['top'])[None, :]
        w = smooth(tcol - 3 * K, tcol - 0.8 * K, yy) * smooth(tcol + 8 * K, tcol + 2 * K, yy)
        wx = smooth(E['cols'].min() - 4, E['cols'].min() + 6 * K, xx) * smooth(E['cols'].max() + 4, E['cols'].max() - 6 * K, xx)
        fb = E.setdefault('fb', np.array([max([y0] + [yy_ for yy_ in range(y0, int(tc)) if _frame_px[yy_, xc]]) for xc, tc in zip(range(x0, x1), tcol[0])], np.float32))
        sy = np.maximum(yy - L * K * w * wx, np.minimum(yy, fb[None, :] + 1.5))   # never pull the glasses frame down
        r = img[y0:y1, x0:x1].copy()
        img[y0:y1, x0:x1] = cv2.remap(r, xx - x0, (sy - y0).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
def glance(img, gx, gy):
    if abs(gx) < 0.02 and abs(gy) < 0.02: return
    for k, E in EYE.items():
        cx, cy = E['iris']; R = 24 * K; x0, x1, y0, y1 = int(cx - R - 12), int(cx + R + 12), int(cy - R - 12), int(cy + R + 12)
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32); r = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        w = (1 - smooth(15.5 * K, 24 * K, r)) * cv2.GaussianBlur(emask_d[y0:y1, x0:x1].astype(np.float32), (0, 0), 3.0)
        roi = img[y0:y1, x0:x1]
        img[y0:y1, x0:x1] = cv2.remap(roi, (xx - x0 - gx * 2.6 * K * w).astype(np.float32), (yy - y0 - gy * 2.6 * K * w).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
_gb = g('glasses.glint_box')  # x0, y0, x1, y1 (source px)
gx0, gx1, gy0, gy1 = [int(v) for v in (U(_gb[0], _gb[1])[0], U(_gb[2], _gb[1])[0], U(_gb[0], _gb[1])[1], U(_gb[2], _gb[3])[1])]
_g = cv2.cvtColor(base_u, cv2.COLOR_BGR2GRAY)[gy0:gy1, gx0:gx1]
FRAME_M = ((_g < 100).astype(np.float32) * (1 - cv2.dilate(emask_d, np.ones((9, 9), np.uint8))[gy0:gy1, gx0:gx1])).astype(np.float32)
FRAME_M = cv2.GaussianBlur(FRAME_M, (0, 0), 0.8)
_gy, _gx = np.mgrid[gy0:gy1, gx0:gx1].astype(np.float32)
def glint(img, t):
    for g0 in GLINTS:
        d = (t - g0) / 0.62
        if 0 <= d <= 1:
            e = d * d * (3 - 2 * d); c = gx0 - 60 + e * (gx1 - gx0 + 120); coord = (_gx + 0.55 * (_gy - gy0)) - c
            h = np.exp(-(coord / (15.0 * KS)) ** 2) * math.sin(math.pi * d) ** 0.7 * FRAME_M
            reg = img[gy0:gy1, gx0:gx1].astype(np.float32); hh = h[..., None]
            img[gy0:gy1, gx0:gx1] = np.clip(reg * (1 - hh) + np.array([250, 250, 246], np.float32) * hh, 0, 255).astype(np.uint8)
# ---- brows: smooth vertical profile (brow band moves, forehead above compresses, strip above the glasses stretches)
BROWS = {k: tuple(g('brows.' + k)) for k in 'LR'}  # x0, y0, x1, y1 per brow (source px)
_br = g('brows.region')
BY0, BY1, BX0, BX1 = [int(v) for v in (U(_br[0], _br[1])[1], U(_br[0], _br[3])[1], U(_br[0], _br[1])[0], U(_br[2], _br[3])[0])]
by_, bx_ = np.mgrid[BY0:BY1, BX0:BX1].astype(np.float32); bsx = OX + bx_ / K; bsy = OY + by_ / K
BP = {}
for k, (x0, y0, x1, y1) in BROWS.items():
    pv = smooth(y1 + 3.5, (y0 + y1) / 2 + 5, bsy) * smooth(y0 - 20, y0 - 2, bsy)
    px = smooth(x0 - 16, x0 + 4, bsx) * smooth(x1 + 16, x1 - 4, bsx)
    inner = smooth(x0, x1, bsx) if k == 'L' else smooth(x1, x0, bsx)
    BP[k] = ((pv * px).astype(np.float32), inner.astype(np.float32), 1.0 if k == 'L' else -1.0)
def draw_brows(img, up_L, up_R, focus):
    if max(abs(up_L), abs(up_R), focus) < 0.02: return
    dyb = np.zeros_like(by_); dxb = np.zeros_like(bx_)
    for k, upk in (('L', up_L), ('R', up_R)):
        P, inner, sgn = BP[k]
        dyb += P * (upk - focus * (1.5 + 2.2 * inner)); dxb += -sgn * P * focus * 2.8 * inner
    r = img[BY0:BY1, BX0:BX1].copy()
    img[BY0:BY1, BX0:BX1] = cv2.remap(r, (bx_ - BX0 + dxb * K).astype(np.float32), (by_ - BY0 + dyb * K).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
# ---- cheeks (smile): skin under the glasses rises a little
_cr = g('cheeks.region')  # x0, y0, x1, y1
CY0, CY1, CX0, CX1 = [int(v) for v in (U(_cr[0], _cr[1])[1], U(_cr[0], _cr[3])[1], U(_cr[0], _cr[1])[0], U(_cr[2], _cr[1])[0])]
cy_, cx_ = np.mgrid[CY0:CY1, CX0:CX1].astype(np.float32); csx = OX + cx_ / K; csy = OY + cy_ / K
CW = sum(np.exp(-(((csx - xc) / 30.0) ** 2 + ((csy - g('cheeks.center_y')) / 22.0) ** 2)) for xc in g('cheeks.centers_x')) * smooth(*g('cheeks.fade_top_y'), csy) * smooth(*g('cheeks.fade_bottom_y'), csy)
CW = CW.astype(np.float32)
def draw_cheeks(img, s):
    if s < 0.02: return
    r = img[CY0:CY1, CX0:CX1].copy()
    img[CY0:CY1, CX0:CX1] = cv2.remap(r, cx_ - CX0, (cy_ - CY0 + s * 3.0 * K * CW).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

# =============================================================== frame
def pose(t):
    if a.force_pose:
        v = [float(q) for q in a.force_pose.split(',')] + [0, 0, 0]; return v[0], v[1], v[2], 0.0
    if not USE_YAW:
        return 0.0, at(NOD2, t), at(ANG, t), at(NOD2, t)  # yaw=0, pitch=nod (src px), roll=tilt deg, nod=nod
    return at(YAW, t), at(PITCH, t), at(ROLL, t), at(NOD, t)
def maps_at(t, br, lift, hair=False):
    if USE_YAW or a.force_pose:
        if a.force_pose:
            yaw, pit, roll, nod = pose(t)
        elif hair:
            yaw, pit, roll, nod = at(HYAW, t), at(HPIT, t), at(HROLL, t), at(HNOD, t)
        else:
            yaw, pit, roll, nod = at(YAW, t), at(PITCH, t), at(ROLL, t), at(NOD, t)
        return field(yaw, pit, roll, nod, br, lift)
    ang, nod = (at(HANG, t), at(HNOD2, t)) if hair else (at(ANG, t), at(NOD2, t))
    return field_tilt(ang, nod, br, lift)
def frame(t):
    img = under_u.copy(); ex = expr_at(t)
    draw_cheeks(img, ex['smile'])
    draw_face(img, mouth_at(t), ex['smile'])
    glance(img, at(GAZEX, t), at(GAZEY, t))
    draw_squint(img, ex['smile'] * 0.9)
    lid_lower(img, 2.0 * ex['focus'])
    draw_blink(img, blink_val(t))
    bra = at(BROW, t) * 2.6
    draw_brows(img, bra + 5.5 * ex['see'] + 0.8 * ex['smile'], bra + 2.5 * ex['see'] + 0.8 * ex['smile'], ex['focus'])
    glint(img, t)
    br = 0.006 * math.sin(2 * math.pi * t / 3.6); lift = at(LIFT, t) * 3.0
    mx, my = maps_at(t, br, lift, hair=False)
    head = cv2.remap(img, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
    al = cv2.remap(alpha_u, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)[..., None]
    out = plate_u * (1 - al) + head * al
    hx, hy = maps_at(t, br, lift, hair=True)
    hp = cv2.remap(hairPM, hx, hy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    out = out * (1 - hp[..., 3:4]) + hp[..., :3]
    return np.clip(out, 0, 255).astype(np.uint8)
def work(i): return frame(i / FPS - a.head).tobytes()
def track_dump():
    ts = np.arange(NF) / FPS - a.head
    d = {'t': ts.round(4).tolist(), 'motion': a.motion,
         'yaw': [round(pose(t)[0], 3) for t in ts], 'pitch': [round(pose(t)[1], 3) for t in ts],
         'roll': [round(pose(t)[2], 3) for t in ts], **{k: [round(expr_at(t)[k], 3) for t in ts] for k in EXPRS}}
    if not USE_YAW:
        d['ang'] = [round(at(ANG, t), 3) for t in ts]; d['nod'] = [round(at(NOD2, t), 3) for t in ts]
    return d

if __name__ == '__main__':
    if a.frames:
        for t in [float(v) for v in a.frames.split(',')]: cv2.imwrite(f'{a.out}_t{t:05.2f}.png', frame(t))
        sys.exit(0)
    cmd = [*(["nice", "-n", "10"] if shutil.which("nice") else []), 'ffmpeg', '-nostdin', '-y', '-loglevel', 'error', '-filter_threads', '2',
           '-threads', '2', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{SZ}x{SZ}', '-r', str(FPS), '-i', '-',
           '-threads', '1', '-i', a.wav,
           '-af', f'adelay={int(a.head * 1000)}:all=1,apad', '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p',
           '-threads', '4', '-c:v', 'libx264', '-preset', 'medium', '-crf', '15', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
           '-c:a', 'aac', '-b:a', house_standards.audio_bitrate(), '-ar', str(int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))), '-t', f'{NF / FPS:.4f}', '-movflags', '+faststart', a.out]
    pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    with mp.get_context('fork').Pool(a.workers) as pool:
        for b in pool.imap(work, range(NF), chunksize=4): pr.stdin.write(b)
    pr.stdin.close(); pr.wait()
    tl = {'frames': NF, 'fps': FPS, 'head_offset_s': a.head, 'motion': a.motion, 'blinks': BL, 'brows': BR_T, 'glints': GLINTS, 'nods': NOD_T, 'crop': [OX, OY, CS], 'size': SZ,
          'expr_windows': XWIN, 'head_cues': [(s, c) for s, c in HEADC], 'tracks': track_dump()}
    json.dump(tl, open(a.out + '.timeline.json', 'w'))
    print('wrote', a.out, NF, 'frames')
