# House 60 fps encode cap side by side, 2026-12-21

Owner decision: the proposed 15.8M cap is the pick. Lock it in.

This was a labeled side by side, not a blind test.

Same source: Metal Gear Solid raw render, 1080x1920, 60 fps, 48.32 s, 2898 frames, NVENC cq 8. Audio copied unchanged.

| Encode | maxrate | bufsize | Video bitrate | Size |
|---|---|---|---|---|
| Previous house 60 fps cap | 14M | 28M | 13.70 Mb/s | 84.7 MB |
| Picked 60 fps cap | 15.8M | 28M | 15.45 Mb/s | 95.3 MB |

Both video bitrates are under the 16 Mb/s house limit.

The two video bitstreams differ. House video MD5 `31a99a0784c0555816577e42bc1d95d3`. Picked video MD5 `24b974f3c545219c0a02c1149d48cf7e`.

House keys after the lock: `encode.final.maxrate_60fps` 15.8M, `encode.final.bufsize_60fps` 28M. The 30 fps keys stay `maxrate_30fps` 11.8M and `bufsize_30fps` 20M.
