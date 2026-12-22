#!/usr/bin/env python3
# Source: REVAMP quality research 2026-12-11 (references/house/revamp-quality-findings.md). Thresholds: house qa_thresholds.
"""Objective presenter-quality metrics (Shorts Director revamp). Usage:
vqmetrics.py VIDEO --ss S --t T --roi name:x:y:w:h [--roi ...] [--json out]
Per ROI: sigma (Immerkaer noise est, luma 8-bit units), speckle% (|Y-median5|>10),
tdiff (mean |Y_t-Y_t-1|, temporal boil incl motion), tdiff_hp (temporal diff of high-pass residual = grain/noise boil),
lumflick (std of frame-to-frame ROI mean-luma change), sharp (mean |Laplacian|), chroma_sigma (Cb/Cr Immerkaer)."""
import argparse, json, shutil, subprocess, numpy as np, cv2, sys
def immerkaer(img):
    k = np.array([[1,-2,1],[-2,4,-2],[1,-2,1]], np.float32)
    h, w = img.shape
    s = np.abs(cv2.filter2D(img.astype(np.float32), -1, k))[1:-1,1:-1].sum()
    return s * np.sqrt(0.5*np.pi) / (6*(w-2)*(h-2))
def frames(path, ss, t):
    p = subprocess.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=width,height","-of","csv=p=0",path],capture_output=True,text=True,timeout=30)
    w,h = map(int,p.stdout.strip().split(",")[:2])
    cmd=[*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg","-nostdin","-v","error","-filter_threads","3","-threads","4","-ss",str(ss),"-t",str(t),"-i",path,"-vf","format=yuv444p","-f","rawvideo","-"]
    pr = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = w*h*3
    while True:
        b = pr.stdout.read(n)
        if len(b) < n: break
        a = np.frombuffer(b, np.uint8).reshape(3,h,w)
        yield a
def main():
    ap=argparse.ArgumentParser(); ap.add_argument("video"); ap.add_argument("--ss",type=float,default=0); ap.add_argument("--t",type=float,default=8)
    ap.add_argument("--roi",action="append",required=True); ap.add_argument("--json")
    a=ap.parse_args()
    rois=[(r.split(":")[0],*map(int,r.split(":")[1:])) for r in a.roi]
    acc={r[0]:{"sigma":[],"speckle":[],"tdiff":[],"tdiff_hp":[],"mean":[],"sharp":[],"csig":[]} for r in rois}
    prev={}
    for f in frames(a.video,a.ss,a.t):
        for name,x,y,w,h in rois:
            Y=f[0,y:y+h,x:x+w].astype(np.float32); U=f[1,y:y+h,x:x+w]; V=f[2,y:y+h,x:x+w]
            d=acc[name]
            d["sigma"].append(immerkaer(Y))
            med=cv2.medianBlur(f[0,y:y+h,x:x+w],5).astype(np.float32)
            d["speckle"].append(float((np.abs(Y-med)>10).mean()*100))
            d["mean"].append(float(Y.mean()))
            d["sharp"].append(float(np.abs(cv2.Laplacian(Y,cv2.CV_32F)).mean()))
            d["csig"].append((immerkaer(U)+immerkaer(V))/2)
            hp=Y-cv2.GaussianBlur(Y,(0,0),1.5)
            if name in prev:
                pY,php=prev[name]
                d["tdiff"].append(float(np.abs(Y-pY).mean())); d["tdiff_hp"].append(float(np.abs(hp-php).mean()))
            prev[name]=(Y,hp)
    out={}
    for name,d in acc.items():
        m=np.array(d["mean"])
        out[name]={"frames":len(m),"sigma":round(float(np.mean(d["sigma"])),3),"speckle_pct":round(float(np.mean(d["speckle"])),3),
          "tdiff":round(float(np.mean(d["tdiff"])),3),"tdiff_hp":round(float(np.mean(d["tdiff_hp"])),3),
          "lumflick":round(float(np.std(np.diff(m))),3),"sharp":round(float(np.mean(d["sharp"])),3),"chroma_sigma":round(float(np.mean(d["csig"])),3),"yavg":round(float(m.mean()),2)}
    s=json.dumps(out,indent=1); print(s)
    if a.json: open(a.json,"w").write(s)
if __name__ == "__main__":
    main()
