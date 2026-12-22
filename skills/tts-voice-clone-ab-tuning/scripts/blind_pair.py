#!/usr/bin/env python3
"""Make a blind A/B pair: mux two audio tracks onto the same video under neutral letters, write the key to a hidden file.
Usage: blind_pair.py video.mp4 A.wav "A label" B.wav "B label" OUT_DIR [letters=PQ]
Writes OUT_DIR/<L1>.mp4, OUT_DIR/<L2>.mp4 and OUT_DIR/.key-do-not-share.txt. Loudness-match A and B before calling.
Never reveal the key until the owner has picked; then record the pick and the reason in the notes."""
import os, random, subprocess, sys
vid, a, la, b, lb, out = sys.argv[1:7]; letters = sys.argv[7] if len(sys.argv) > 7 else 'PQ'
os.makedirs(out, exist_ok=True)
sides = [(a, la), (b, lb)]; random.SystemRandom().shuffle(sides)
for L, (wav, _) in zip(letters, sides):
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', vid, '-i', wav, '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k',
                    '-shortest', '-movflags', '+faststart', f'{out}/{L}.mp4'], check=True, timeout=180)
with open(f'{out}/.key-do-not-share.txt', 'w') as f:
    for L, (wav, lab) in zip(letters, sides): f.write(f'{L}.mp4 = {lab} ({os.path.basename(wav)})\n')
print('wrote', ', '.join(f'{L}.mp4' for L in letters), '+ hidden key')
