/**
 * Unmodified mediabunny preview muxer (MPL-2.0 via npm, never vendored or patched).
 * Production ChaosCut audio mastering stays on the existing two-pass linear path.
 */
import {
  AudioBufferSource,
  BufferTarget,
  CanvasSource,
  Mp4OutputFormat,
  Output,
  QUALITY_HIGH,
} from "mediabunny";

export type MuxPreviewOptions = {
  fastStart?: "in-memory" | "reserve";
  maximumPacketCount?: number;
  includeAudio?: boolean;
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

export async function createPreviewMuxSession(
  canvas: HTMLCanvasElement | OffscreenCanvas,
  options: MuxPreviewOptions = {},
): Promise<{
  output: Output;
  target: BufferTarget;
  videoSource: CanvasSource;
  audioSource: AudioBufferSource | null;
  finalize: () => Promise<ArrayBuffer>;
  cancel: () => Promise<void>;
}> {
  const fastStart = options.fastStart ?? "in-memory";
  if (fastStart === "reserve") {
    const cap = options.maximumPacketCount;
    if (typeof cap !== "number" || !Number.isInteger(cap) || cap <= 0) {
      throw new Error("fastStart='reserve' requires a positive integer maximumPacketCount");
    }
  }
  const format = new Mp4OutputFormat({ fastStart });
  const target = new BufferTarget();
  const output = new Output({ format, target });
  const trackMeta =
    fastStart === "reserve"
      ? { maximumPacketCount: options.maximumPacketCount as number }
      : undefined;
  const videoSource = new CanvasSource(canvas, {
    codec: "avc",
    bitrate: QUALITY_HIGH,
  });
  output.addVideoTrack(videoSource, trackMeta);
  const audioSource =
    options.includeAudio === false
      ? null
      : new AudioBufferSource({
          codec: "aac",
          bitrate: QUALITY_HIGH,
        });
  if (audioSource) {
    output.addAudioTrack(audioSource, trackMeta);
  }
  await output.start();
  return {
    output,
    target,
    videoSource,
    audioSource,
    finalize: async () => {
      await output.finalize();
      if (!target.buffer) {
        throw new Error("MP4 buffer unavailable after output.finalize()");
      }
      return target.buffer;
    },
    cancel: () => output.cancel(),
  };
}
