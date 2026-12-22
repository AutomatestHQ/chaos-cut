// Pure maths for the one-continuous-camera board. No imports: runs under plain node and inside Remotion.
export interface CamKey { frame: number; x: number; y: number; zoom: number }
export interface Cam { x: number; y: number; zoom: number }

const cr = (p0: number, p1: number, p2: number, p3: number, u: number): number => {
  // Centripetal-free uniform Catmull-Rom: C1 continuous, so the camera never stops dead at a key.
  const u2 = u * u, u3 = u2 * u;
  return 0.5 * ((2 * p1) + (-p0 + p2) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u2 + (-p0 + 3 * p1 - 3 * p2 + p3) * u3);
};

/** Camera at a frame. Position is interpolated in board px, zoom in log space (a zoom moves by a constant ratio per frame). */
export const cameraAt = (keys: CamKey[], frame: number): Cam => {
  if (keys.length === 0) return { x: 0, y: 0, zoom: 1 };
  if (frame <= keys[0].frame) return { x: keys[0].x, y: keys[0].y, zoom: keys[0].zoom };
  const last = keys[keys.length - 1];
  if (frame >= last.frame) return { x: last.x, y: last.y, zoom: last.zoom };
  let i = 0;
  while (keys[i + 1].frame <= frame) i++;
  const k0 = keys[Math.max(0, i - 1)], k1 = keys[i], k2 = keys[i + 1], k3 = keys[Math.min(keys.length - 1, i + 2)];
  const u = (frame - k1.frame) / (k2.frame - k1.frame);
  return {
    x: cr(k0.x, k1.x, k2.x, k3.x, u),
    y: cr(k0.y, k1.y, k2.y, k3.y, u),
    zoom: Math.exp(cr(Math.log(k0.zoom), Math.log(k1.zoom), Math.log(k2.zoom), Math.log(k3.zoom), u)),
  };
};

export const clamp01 = (x: number): number => Math.min(1, Math.max(0, x));
export const easeOutExpo = (t: number): number => (t >= 1 ? 1 : 1 - Math.pow(2, -10 * clamp01(t)));

/** Speed of the camera in board px per frame; the tests assert it never reaches 0 between the first and last key. */
export const cameraSpeed = (keys: CamKey[], frame: number): number => {
  const a = cameraAt(keys, frame), b = cameraAt(keys, frame + 1);
  return Math.hypot(b.x - a.x, b.y - a.y) + Math.abs(Math.log(b.zoom / a.zoom)) * 1000;
};
