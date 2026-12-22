"""QA pack for a rig clip: contact sheet, 2x head-tracked mouth crops, sync plot + lag, smoothness, pose/expression plots, tilt/yaw extremes.
 usage: qa.py portrait.json video.mp4 cues.json words.json voice.wav head_s outdir [t1,t2,... 12 audio times]
 Needs video.mp4.timeline.json (written by render.py). Look at every image; the numbers only back up the eye.
 writes: contact.png, mouth-crops-2x.png, sync_check.png, smoothness.png/json, pose.png, yaw-extremes.png"""
import sys, os, json, subprocess, wave, cv2, numpy as np, matplotlib
matplotlib.use('Agg'); import matplotlib.pyplot as plt
PJ = json.load(open(sys.argv[1])); sys.argv = sys.argv[1:]
vid, cuesf, wordsf, wavf, head, out = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5]), sys.argv[6]
times = [float(x) for x in sys.argv[7].split(',')] if len(sys.argv) > 7 else None  # default: 12 evenly spaced times
os.makedirs(f'{out}/frames', exist_ok=True)
TLJ = json.load(open(vid + '.timeline.json')); OX, OY, CS = TLJ['crop']; K = TLJ['size'] / CS
QA = PJ['qa']
cues = json.load(open(cuesf))['mouthCues']; words = json.load(open(wordsf))
TL = TLJ['tracks']; YAW = np.array(TL['yaw']); PIT = np.array(TL['pitch'])
ZM = float(QA.get('mouth_depth_px', 100.0))  # approx depth of the mouth in the rig (src px), for head-tracked crops
def moff(fi): return int(round(ZM * np.sin(np.radians(YAW[fi])) * K)), int(round(0.85 * ZM * np.sin(np.radians(PIT[fi])) * K))
def cue(t):
    for c in cues:
        if c['start'] <= t < c['end']: return c['value']
    return 'X'
def word(t):
    for w in words:
        if w['s'] - 0.03 <= t <= w['e']: return w['w'].strip()
    return '-'
# read all frames once
cap = cv2.VideoCapture(vid); fps = cap.get(cv2.CAP_PROP_FPS); frames = []
while True:
    ok, f = cap.read()
    if not ok: break
    frames.append(f)
N = len(frames); print('frames', N, 'fps', fps)
if times is None: times = list(np.linspace(0.1, N / fps - head - 0.6, 12).round(2))
_mb = QA['mouth_box']  # x0, x1, y0, y1 in source px
x0, x1, y0, y1 = int((_mb[0] - OX) * K), int((_mb[1] - OX) * K), int((_mb[2] - OY) * K), int((_mb[3] - OY) * K)
full, crops = [], []
for i, t in enumerate(times):
    fi = min(N - 1, int(round((t + head) * fps))); im = frames[fi]; lab = f'{t:.2f}s {cue(t)} "{word(t)}"'
    cv2.imwrite(f'{out}/frames/f{i + 1:02d}_t{t:.2f}.png', im)
    s = cv2.resize(im, (360, 360), interpolation=cv2.INTER_AREA); cv2.rectangle(s, (0, 0), (360, 22), (255, 255, 255), -1)
    cv2.putText(s, lab, (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (0, 0, 160), 1, cv2.LINE_AA); full.append(s)
    ox, oy = moff(fi)
    c = cv2.resize(im[y0 + oy:y1 + oy, x0 + ox:x1 + ox], (int((x1 - x0) * 1.0), int((y1 - y0) * 1.0)), interpolation=cv2.INTER_CUBIC); c = cv2.resize(c, (400, int(400 * c.shape[0] / c.shape[1])))
    cv2.rectangle(c, (0, 0), (400, 22), (255, 255, 255), -1); cv2.putText(c, lab, (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 160), 1, cv2.LINE_AA); crops.append(c)
while len(full) % 4: full.append(np.full_like(full[0], 255))
cv2.imwrite(f'{out}/contact.png', np.vstack([np.hstack(full[i:i + 4]) for i in range(0, len(full), 4)]))
while len(crops) % 4: crops.append(np.full_like(crops[0], 255))
cv2.imwrite(f'{out}/mouth-crops-2x.png', np.vstack([np.hstack(crops[i:i + 4]) for i in range(0, len(crops), 4)]))
# ---- mouth openness + sync
area = []
for fi_, f in enumerate(frames):
    ox, oy = moff(fi_); m = f[y0 + oy:y1 + oy, x0 + ox:x1 + ox].astype(int); R, G, B = m[:, :, 2], m[:, :, 1], m[:, :, 0]
    area.append(int((((R - G >= 28) & (R < 225)) | ((R > 205) & (G > 205) & (B > 205))).sum()))
area = np.array(area, float)
w = wave.open(wavf); a = np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32768; sr = w.getframerate()
fig, ax = plt.subplots(2, 1, figsize=(14, 5), sharex=True)
ax[0].plot(np.arange(len(a)) / sr + head, a, lw=0.4); ax[0].set_ylabel('voice')
for x in words: ax[0].text(x['s'] + head, 0.9 * abs(a).max(), x['w'].strip(), fontsize=7, rotation=30)
ax[1].plot(np.arange(N) / fps, area, 'r-', lw=0.9); ax[1].set_ylabel('mouth-open px (video)'); ax[1].set_xlabel('s (video time)')
for x in ax: x.grid(alpha=.3)
plt.tight_layout(); plt.savefig(f'{out}/sync_check.png', dpi=110); plt.close()
# cross-correlation of mouth opening vs speech envelope -> lag estimate
env = np.array([np.sqrt(np.mean(a[i:i + sr // 50] ** 2)) for i in range(0, len(a), sr // fps and int(sr / fps))]); 
tv = np.arange(N) / fps; ta = np.arange(len(env)) / fps + head
envi = np.interp(tv, ta, env, left=0, right=0)
def z(x): return (x - x.mean()) / (x.std() + 1e-9)
lags = np.arange(-12, 13); cc = [np.mean(z(area)[max(0, l):N + min(0, l)] * z(envi)[max(0, -l):N - max(0, l)]) for l in lags]
best = int(lags[int(np.argmax(cc))])
# ---- smoothness
g = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for f in frames]
_hr = QA['head_roi_out']  # y0, y1, x0, x1 in output px: forehead + hair + glasses, no mouth
win = cv2.createHanningWindow((_hr[3] - _hr[2], _hr[1] - _hr[0]), cv2.CV_32F)
roi = lambda im: im[_hr[0]:_hr[1], _hr[2]:_hr[3]]
sh = [(0.0, 0.0)]
for i in range(1, N):
    (dx, dy), _ = cv2.phaseCorrelate(roi(g[i - 1]), roi(g[i]), win); sh.append((dx, dy))
sh = np.array(sh); pos = np.cumsum(sh, 0)
acc = np.diff(sh, axis=0)  # second difference of position per frame
_tr = QA['torso_roi_out']  # y0, y1, x0, x1 in output px
sh_roi = lambda im: im[_tr[0]:_tr[1], _tr[2]:_tr[3]]
sh2 = [(0.0, 0.0)]
win2 = cv2.createHanningWindow((_tr[3] - _tr[2], _tr[1] - _tr[0]), cv2.CV_32F)
for i in range(1, N):
    (dx, dy), _ = cv2.phaseCorrelate(sh_roi(g[i - 1]), sh_roi(g[i]), win2); sh2.append((dx, dy))
sh2 = np.array(sh2)
dmouth = np.abs(np.diff(area)); gdiff = np.array([np.abs(g[i] - g[i - 1]).mean() for i in range(1, N)])
stat = dict(frames=N, fps=fps, mouth_lag_frames_best=best, mouth_lag_ms=round(best * 1000 / fps, 1),
            head_speed_px_per_frame_max=float(np.abs(sh).max()), head_jerk_px_max=float(np.abs(acc).max()), head_jerk_px_p99=float(np.percentile(np.abs(acc), 99)),
            torso_speed_px_per_frame_max=float(np.abs(sh2).max()),
            mouth_area_delta_max=float(dmouth.max()), mouth_area_delta_p99=float(np.percentile(dmouth, 99)), mouth_area_range=[float(area.min()), float(area.max())],
            frame_diff_max=float(gdiff.max()), frame_diff_median=float(np.median(gdiff)), frame_diff_max_over_p99=float(gdiff.max() / np.percentile(gdiff, 99)))
json.dump(stat, open(f'{out}/smoothness.json', 'w'), indent=1); print(json.dumps(stat, indent=1))
fig, ax = plt.subplots(4, 1, figsize=(13, 9), sharex=True)
ax[0].plot(tv, pos[:, 0], label='head x'); ax[0].plot(tv, pos[:, 1], label='head y'); ax[0].set_ylabel('head px (cumulative)'); ax[0].legend()
ax[1].plot(tv[1:], acc[:, 0], lw=.7, label='d2x'); ax[1].plot(tv[1:], acc[:, 1], lw=.7, label='d2y'); ax[1].set_ylabel('head 2nd diff (px/frame^2)'); ax[1].legend()
ax[2].plot(tv, area, 'r-'); ax[2].set_ylabel('mouth px'); ax[3].plot(tv[1:], gdiff, 'k-', lw=.8); ax[3].set_ylabel('mean |frame diff|'); ax[3].set_xlabel('s')
for x in ax: x.grid(alpha=.3)
plt.tight_layout(); plt.savefig(f'{out}/smoothness.png', dpi=100)

fig, ax = plt.subplots(2, 1, figsize=(13, 5), sharex=True)
if 'ang' in TL:
    ax[0].plot(tv, TL['ang'], label='tilt deg'); ax[0].plot(tv, TL['nod'], label='nod src px'); ax[0].plot(tv, TL['roll'], label='roll=tilt', alpha=0.4)
else:
    ax[0].plot(tv, YAW, label='yaw deg'); ax[0].plot(tv, PIT, label='pitch deg'); ax[0].plot(tv, TL['roll'], label='roll deg')
ax[0].legend(); ax[0].set_ylabel('pose')
ylo, yhi = ax[0].get_ylim()
for x in words: ax[0].text(x['s'] + head, yhi, x['w'].strip(), fontsize=7, rotation=30, va='bottom')
ax[0].set_ylim(ylo, yhi + 0.4 * (yhi - ylo))
for k in ('smile', 'see', 'focus'): ax[1].plot(tv, TL[k], label=k)
ax[1].legend(); ax[1].set_ylabel('expression'); ax[1].set_xlabel('s (video time)')
for x in ax: x.grid(alpha=.3)
plt.tight_layout(); plt.savefig(f'{out}/pose.png', dpi=100)
# yaw / tilt extremes + a near-rest frame
KEY = np.array(TL['ang']) if 'ang' in TL else YAW
ii = [int(np.argmin(KEY)), int(np.argmin(np.abs(KEY) + 50 * (np.arange(N) < 20))), int(np.argmax(KEY))]
row = []
for i in ii:
    s_ = cv2.resize(frames[i], (540, 540), interpolation=cv2.INTER_AREA); cv2.rectangle(s_, (0, 0), (540, 24), (255, 255, 255), -1)
    lab = f'{i / fps - head:.2f}s tilt {KEY[i]:+.2f} nod {PIT[i]:+.2f}' if 'ang' in TL else f'{i / fps - head:.2f}s yaw {YAW[i]:+.1f} pitch {PIT[i]:+.1f}'
    cv2.putText(s_, lab, (6, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 160), 1, cv2.LINE_AA); row.append(s_)
    cv2.imwrite(f'{out}/frames/ext_{KEY[i]:+.2f}_t{i / fps - head:.2f}.png', frames[i])
cv2.imwrite(f'{out}/yaw-extremes.png', np.hstack(row))
