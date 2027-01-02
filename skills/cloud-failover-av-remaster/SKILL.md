---
name: cloud-failover-av-remaster
description: Remaster presenter videos and 9:16 Shorts on CPU-only Cloud VMs when a local GPU workstation is offline. Do not use for ROG native-GPU sessions.
license: MIT
metadata:
  author: AutomatestHQ
  tags: [cloud-failover, cpu-remaster, dereverb, broadcast-hd, shorts]
---

# Cloud-VM CPU Audio/Video Failover Remaster

Execute deterministic 0-MiB-VRAM Broadcast-HD 4-zone presenter restoration, DeepFilterNet3/STFT voice de-echo, Internet Archive HTTP-Range keyframe gameplay slicing, and dual Studio-Master + Drive-RPC MP4 delivery when `rog` GPU is offline.

## Validation Gate

- Verify `ffmpeg -protocol_whitelist file,pipe`, house key `loudness.integrated_lufs` (+/- 0.25 LU), house key `loudness.true_peak_max_dbtp`, and `0%` non-commercial GAN weights.
