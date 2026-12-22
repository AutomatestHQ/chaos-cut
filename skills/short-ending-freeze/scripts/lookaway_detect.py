#!/usr/bin/env python3
"""Find the exact frame where a presenter stops performing (looks down / away, reaches for the phone) so the clip can be frozen or cut BEFORE it.
Method (all on the SOURCE video, presenter time = source time): take a template of the glasses/eyes region from a clean reference frame, template-match it
per frame inside a padded search window (head x/y drift + score), and measure bottom-half frame-difference (hand motion). Onset = first frame after the
reference where |dx|>=DX or |dy|>=DY from the pre-reference baseline, or the match score falls by >= SCORE_DROP.
Usage: lookaway_detect.py VIDEO --ref-frame N --roi X Y W H [--start N --end N] [--dx 5 --dy 20 --score-drop 0.1] [--csv out.csv] [--strip strip.jpg] [--roi-crop crop.jpg]
 --roi is in SOURCE pixels around the glasses/eyes (e.g. 70 160 370 170 on a 720x1280 chest-up selfie).
 ALWAYS write --roi-crop (a full-size crop of the ROI on the ref frame, plus a sibling *_boxed.jpg with the rectangle): a ROI picked on a thumbnail strip can hit the hair and move the onset by several frames. Confirm the crop shows the glasses/eyes before trusting the table.
 Name the freeze in SOURCE frames, then map to the edited A-roll with map_edit_frames.py (fps conform in build_edit.py can add a frame). Do not assume OpenCV ships a face cascade; many minimal builds have no CascadeClassifier — this script is a glasses template track, not a detector.
Output: a per-frame table, then "ONSET frame N (t s)" and "last clean frame = onset-1" candidates. THEN LOOK at --strip (every frame around the onset) and check against
word ends (words.json) and voice energy: the last word must end before the freeze frame. Do not trust a reviewer's rounded timestamp or a paraphrase of the defect."""
import argparse, sys
import cv2, numpy as np
ap = argparse.ArgumentParser(); ap.add_argument("video"); ap.add_argument("--ref-frame", type=int, required=True)
ap.add_argument("--roi", type=int, nargs=4, required=True, metavar=("X", "Y", "W", "H")); ap.add_argument("--start", type=int); ap.add_argument("--end", type=int)
ap.add_argument("--pad", type=int, default=90); ap.add_argument("--dx", type=float, default=5); ap.add_argument("--dy", type=float, default=20)
ap.add_argument("--score-drop", type=float, default=0.10); ap.add_argument("--csv"); ap.add_argument("--strip"); ap.add_argument("--roi-crop", help="full-size ROI crop of the ref frame (also writes *_boxed.jpg)")
a = ap.parse_args()
cap = cv2.VideoCapture(a.video); fps = cap.get(cv2.CAP_PROP_FPS) or 30; n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
start = a.start if a.start is not None else max(0, a.ref_frame - 12); end = min(a.end if a.end is not None else n - 1, n - 1)
def frame(i):
    cap.set(cv2.CAP_PROP_POS_FRAMES, i); ok, im = cap.read()
    if not ok: sys.exit(f"cannot read frame {i}")
    return cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
x, y, w, h = a.roi; ref = frame(a.ref_frame); tpl = ref[y:y + h, x:x + w]
H, W = ref.shape; x0, y0 = max(0, x - a.pad), max(0, y - a.pad); x1, y1 = min(W, x + w + a.pad), min(H, y + h + a.pad)
if a.roi_crop:
    cap.set(cv2.CAP_PROP_POS_FRAMES, a.ref_frame); ok, bgr = cap.read()
    if not ok: sys.exit("cannot read ref frame for --roi-crop")
    cv2.imwrite(a.roi_crop, bgr[y:y + h, x:x + w])
    boxed = bgr.copy(); cv2.rectangle(boxed, (x, y), (x + w, y + h), (0, 255, 255), 3)
    boxed_path = a.roi_crop.rsplit(".", 1)[0] + "_boxed.jpg"; cv2.imwrite(boxed_path, boxed)
    print("roi-crop:", a.roi_crop, "boxed:", boxed_path, f"(ref frame {a.ref_frame}, roi {x,y,w,h}) — confirm this is the glasses/eyes before trusting the onset")
rows = []; prev = None
for i in range(start, end + 1):
    g = frame(i); r = cv2.matchTemplate(g[y0:y1, x0:x1], tpl, cv2.TM_CCOEFF_NORMED); _, sc, _, loc = cv2.minMaxLoc(r)
    lo = cv2.resize(g[H // 2:], (W // 4, H // 8)).astype(np.float32); mot = 0.0 if prev is None else float(np.abs(lo - prev).mean()); prev = lo
    rows.append((i, i / fps, loc[0] + x0 - x, loc[1] + y0 - y, float(sc), mot))
base = [r for r in rows if r[0] <= a.ref_frame][-8:]; bx = float(np.median([r[2] for r in base])); by = float(np.median([r[3] for r in base])); bs = float(np.median([r[4] for r in base]))
onset = next((r for r in rows if r[0] > a.ref_frame and (abs(r[2] - bx) >= a.dx or abs(r[3] - by) >= a.dy or r[4] <= bs - a.score_drop)), None)
for r in rows: print(f"{r[0]} {r[1]:.2f}s dx {r[2]:+d} dy {r[3]:+d} score {r[4]:.2f} botMotion {r[5]:.1f}")
if a.csv: open(a.csv, "w").write("frame,t,dx,dy,score,bot_motion\n" + "\n".join(f"{r[0]},{r[1]:.3f},{r[2]},{r[3]},{r[4]:.3f},{r[5]:.2f}" for r in rows))
if onset:
    print(f"ONSET frame {onset[0]} ({onset[1]:.2f} s): head drift dx {onset[2]-bx:+.0f} dy {onset[3]-by:+.0f}, score {onset[4]:.2f} (baseline {bs:.2f}). "
          f"Candidate last clean frame = {onset[0]-1} ({(onset[0]-1)/fps:.3f} s); step back one more if the hand already moves (botMotion) - confirm on the strip.")
    if a.strip:
        import shutil, subprocess
        s0 = max(0, onset[0] - 8); sel = f"between(n\\,{s0}\\,{onset[0] + 7})"
        subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_threads", "3", "-threads", "4", "-i", a.video, "-vf", f"select='{sel}',scale=180:-2,drawtext=text='%{{n}}':x=6:y=6:fontsize=24:fontcolor=yellow:box=1:boxcolor=black@0.6,tile=8x2", "-frames:v", "1", "-vsync", "0", a.strip], check=True, timeout=180)
        print("strip:", a.strip, f"(frames {s0}..{onset[0] + 7})")
else: print("no onset found in range: widen --end or lower --dx/--dy")
