#!/usr/bin/env bash
# enc_test.sh REF_LOSSLESS.mkv OUT_DIR: re-run the REVAMP encode A/B (house final vs CRF 19 vs PR #17 CRF 6->13) and a
# YouTube VP9 3 Mbps re-encode simulation; prints size and SSIM/PSNR before and after "YouTube". Evidence: references/house/revamp-quality-findings.md.
set -euo pipefail
R=${1:?lossless reference}; O=${2:?out dir}; mkdir -p "$O"
X="-c:v libx264 -preset slow -profile:v high -g 15 -bf 2 -flags +cgop -pix_fmt yuv420p -color_primaries bt709 -color_trc bt709 -colorspace bt709 -an"
F="-tune film -x264-params aq-mode=3:aq-strength=0.8:deblock=-1,-1"
ffmpeg -v error -y -i "$R" $X -crf 19 "$O/E1_crf19.mp4"
ffmpeg -v error -y -i "$R" -c:v libx264 -preset slow -crf 6 -pix_fmt yuv444p -an "$O/E2_int444.mp4" && ffmpeg -v error -y -i "$O/E2_int444.mp4" $X -crf 13 "$O/E2_pr17_crf13.mp4"
ffmpeg -v error -y -i "$R" $X -crf "$(python3 "$(dirname "${BASH_SOURCE[0]}")/../../../shared/scripts/house_standards.py" get encode.final.crf)" $F "$O/E4_crf18_film.mp4"   # E4 = the house final encode
for f in E1_crf19 E2_pr17_crf13 E4_crf18_film; do
  ffmpeg -v error -y -i "$O/$f.mp4" -c:v libvpx-vp9 -b:v 3M -maxrate 4M -bufsize 6M -deadline good -cpu-used 4 -row-mt 1 -threads 2 -pix_fmt yuv420p -an "$O/${f}_yt.webm"
  a=$(ffmpeg -i "$O/$f.mp4" -i "$R" -lavfi "[0][1]ssim;[0][1]psnr" -f null - 2>&1 | grep -oE '(All:[0-9.]+|y:[0-9.]+)' | head -2 | tr '\n' ' ')
  b=$(ffmpeg -i "$O/${f}_yt.webm" -i "$R" -lavfi "[0][1]ssim;[0][1]psnr" -f null - 2>&1 | grep -oE '(All:[0-9.]+|y:[0-9.]+)' | head -2 | tr '\n' ' ')
  echo "$f size_KB=$(du -k "$O/$f.mp4" | cut -f1) upload[$a] afterYT[$b]"
done | tee "$O/results.txt"
