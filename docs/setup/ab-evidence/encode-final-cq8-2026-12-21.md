# House final encode side by side, 2026-12-21

Owner decision: cq 8 is better. Lock it in.

This was a labeled side by side, not a blind test.

Same source: Metal Gear Solid raw render, 1080x1920, 30 fps, 48.32 s, audio copied unchanged.

| Encode | cq | maxrate | Video bitrate | Size |
|---|---|---|---|---|
| Previous house default | 17 | 10M | 9.95 Mb/s | 62.0 MB |
| Picked encode | 8 | 11.8M | 11.74 Mb/s | 72.8 MB |

Both video bitrates are under the 12 Mb/s house limit.

Face-region pixel diffs against the clean pass, limit 64:

| Encode | Max face diff | Frames over 64 |
|---|---|---|
| cq 17 | 98 | 10 |
| cq 8 | 52 | 0 |

House keys after the lock: `encode.final.cq` 8, `encode.final.maxrate_30fps` 11.8M, `encode.final.bufsize_30fps` 20M.
