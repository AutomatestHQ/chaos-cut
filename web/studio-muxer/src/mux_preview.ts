/**
 * Unmodified mediabunny preview muxer. Does not vendor or patch mediabunny sources.
 * Production ChaosCut audio mastering stays on the existing two-pass linear path.
 */
export type MuxPreviewOptions = {
  fastStart?: "in-memory" | "reserve";
};

export function previewMuxPlan(options: MuxPreviewOptions = {}): {
  format: "mp4";
  fastStart: "in-memory" | "reserve";
  packageName: "mediabunny";
} {
  return {
    format: "mp4",
    fastStart: options.fastStart ?? "in-memory",
    packageName: "mediabunny",
  };
}
