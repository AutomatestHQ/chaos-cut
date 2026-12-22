import {Rect, Txt, Node, Img} from '@motion-canvas/2d';
import {Reference} from '@motion-canvas/core';
import {THEME, World, MONO, STAGE_W, STAGE_H} from './kit';

export const MAX_FOOTAGE_SECONDS = 3.0;
export const INSERT_PANEL_RADIUS = 24;
export const INSERT_FRAME_WIDTH = 2;
export const FOOTAGE_PUSH_END_SCALE = 1.04;

/** Top-left pixel rectangle [x, y, width, height] in the 1920x1080 stage frame. */
export type InsertRect = [number, number, number, number];

/**
 * Return a footage insert's duration in seconds and refuse any span over 3.0 s
 * (fair-use B-roll rule). CaptureInsert (first-party screen recordings) is exempt.
 */
export function clipTime(start: number, end: number): number {
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    throw new Error(`clipTime: start (${start}) and end (${end}) must be finite numbers`);
  }
  const duration = end - start;
  if (duration <= 0) {
    throw new Error(`clipTime: end (${end}) must be greater than start (${start})`);
  }
  if (duration > MAX_FOOTAGE_SECONDS + 1e-9) {
    throw new Error(
      `clipTime: footage insert duration ${duration.toFixed(3)}s exceeds ${MAX_FOOTAGE_SECONDS.toFixed(1)}s B-roll limit`,
    );
  }
  return duration;
}

function resolvePanelGeometry(
  rect: InsertRect | undefined,
  x: number | undefined,
  y: number | undefined,
  width: number | undefined,
  height: number | undefined,
  defaultW: number,
  defaultH: number,
): {px: number; py: number; w: number; h: number} {
  if (rect !== undefined) {
    const [rx, ry, rw, rh] = rect;
    return {
      px: rx + rw / 2 - STAGE_W / 2,
      py: ry + rh / 2 - STAGE_H / 2,
      w: rw,
      h: rh,
    };
  }
  return {
    px: x ?? 0,
    py: y ?? 0,
    w: width ?? defaultW,
    h: height ?? defaultH,
  };
}

function DisclosureBadge({
  text,
  panelWidth,
  panelHeight,
  world,
}: {
  text: string;
  panelWidth: number;
  panelHeight: number;
  world: World;
}) {
  const th = THEME[world];
  return (
    <Rect
      layout
      x={panelWidth / 2 - 20}
      y={-panelHeight / 2 + 20}
      offset={[1, -1]}
      padding={[8, 16]}
      radius={10}
      fill={th.panel}
      stroke={th.accent}
      lineWidth={INSERT_FRAME_WIDTH}
      opacity={0.94}
    >
      <Txt
        text={text}
        fontFamily={MONO}
        fontWeight={600}
        fontSize={24}
        fill={th.accent}
      />
    </Rect>
  );
}

export interface FootageInsertProps {
  rect?: InsertRect;
  x?: number;
  y?: number;
  width?: number;
  height?: number;
  radius?: number;
  fullBleed?: boolean;
  tag?: string;
  world?: World;
  start?: number;
  end?: number;
  duration?: number;
  ref?: Reference<Node>;
}

/**
 * Panel-only chrome for a stock footage insert (<= 3.0 s):
 * draws only the rounded accent frame, soft shadow, and optional disclosure tag in the
 * front pass. The video pixels inside the rect are pasted frame-exactly by composite.py.
 */
export function FootageInsert({
  rect,
  x,
  y,
  width,
  height,
  radius,
  fullBleed = false,
  tag,
  world = 'automatest',
  start,
  end,
  duration,
  ref,
}: FootageInsertProps) {
  // Enforce <= 3.0 s B-roll rule on every FootageInsert.
  if (start !== undefined && end !== undefined) {
    clipTime(start, end);
  } else {
    clipTime(0, duration ?? MAX_FOOTAGE_SECONDS);
  }

  const th = THEME[world];
  const {px, py, w, h} = resolvePanelGeometry(
    rect,
    x,
    y,
    width,
    height,
    fullBleed ? STAGE_W : 1280,
    fullBleed ? STAGE_H : 720,
  );
  const isFullBleed = fullBleed || (w >= STAGE_W && h >= STAGE_H);
  const panelRadius = radius ?? (isFullBleed ? 0 : INSERT_PANEL_RADIUS);

  return (
    <Node ref={ref} x={px} y={py}>
      {!isFullBleed ? (
        <Rect
          width={w}
          height={h}
          radius={panelRadius}
          stroke={th.accent}
          lineWidth={INSERT_FRAME_WIDTH}
          shadowColor={th.bgBottom}
          shadowBlur={24}
          shadowOffset={[0, 10]}
        />
      ) : null}
      {tag ? <DisclosureBadge text={tag} panelWidth={w} panelHeight={h} world={world} /> : null}
    </Node>
  );
}

export interface CaptureInsertProps {
  rect?: InsertRect;
  rate?: number;
  tag?: string;
  x?: number;
  y?: number;
  width?: number;
  height?: number;
  radius?: number;
  world?: World;
  ref?: Reference<Node>;
}

/**
 * Panel-only chrome for a first-party screen-capture insert (exempt from the 3.0 s cap):
 * draws only the rounded frame stroke, soft drop shadow, and corner disclosure tag
 * whenever rate > 1 (or an explicit tag is passed). Capture pixels come from composite.py.
 */
export function CaptureInsert({
  rect,
  rate = 1,
  tag,
  x,
  y,
  width,
  height,
  radius = INSERT_PANEL_RADIUS,
  world = 'automatest',
  ref,
}: CaptureInsertProps) {
  if (!Number.isFinite(rate) || rate <= 0) {
    throw new Error(`CaptureInsert: rate (${rate}) must be a positive finite number`);
  }

  const th = THEME[world];
  const {px, py, w, h} = resolvePanelGeometry(rect, x, y, width, height, 1360, 765);
  const disclosureTag = tag ?? (rate > 1 ? `time-lapse ${rate}x` : undefined);

  return (
    <Node ref={ref} x={px} y={py}>
      <Rect
        width={w}
        height={h}
        radius={radius}
        stroke={th.grid}
        lineWidth={INSERT_FRAME_WIDTH}
        shadowColor={th.bgBottom}
        shadowBlur={36}
        shadowOffset={[0, 14]}
      />
      {disclosureTag ? (
        <DisclosureBadge text={disclosureTag} panelWidth={w} panelHeight={h} world={world} />
      ) : null}
    </Node>
  );
}

/** Crop rectangle in top-left source pixels. */
export interface SourceCrop {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface CropLayout {
  viewportWidth: number;
  viewportHeight: number;
  imageWidth: number;
  imageHeight: number;
  offsetX: number;
  offsetY: number;
}

/**
 * Compute clipped-viewport geometry so an <Img> displays the exact source-pixel
 * rectangle `crop` inside a target viewport (e.g. a lower-third still callout).
 */
export function computeCropLayout(
  sourceWidth: number,
  sourceHeight: number,
  crop: SourceCrop,
  targetWidth?: number,
  targetHeight?: number,
): CropLayout {
  if (sourceWidth <= 0 || sourceHeight <= 0) {
    throw new Error(`computeCropLayout: invalid source size ${sourceWidth}x${sourceHeight}`);
  }
  if (crop.width <= 0 || crop.height <= 0) {
    throw new Error(`computeCropLayout: crop size must be positive (${crop.width}x${crop.height})`);
  }
  if (
    crop.x < 0 ||
    crop.y < 0 ||
    crop.x + crop.width > sourceWidth ||
    crop.y + crop.height > sourceHeight
  ) {
    throw new Error(
      `computeCropLayout: crop (${crop.x},${crop.y},${crop.width}x${crop.height}) exceeds source ${sourceWidth}x${sourceHeight}`,
    );
  }

  let viewportWidth: number;
  let viewportHeight: number;
  if (targetWidth !== undefined && targetHeight !== undefined) {
    viewportWidth = targetWidth;
    viewportHeight = targetHeight;
  } else if (targetWidth !== undefined) {
    viewportWidth = targetWidth;
    viewportHeight = targetWidth * (crop.height / crop.width);
  } else if (targetHeight !== undefined) {
    viewportHeight = targetHeight;
    viewportWidth = targetHeight * (crop.width / crop.height);
  } else {
    viewportWidth = crop.width;
    viewportHeight = crop.height;
  }

  const scaleX = viewportWidth / crop.width;
  const scaleY = viewportHeight / crop.height;
  const cropCenterX = crop.x + crop.width / 2;
  const cropCenterY = crop.y + crop.height / 2;

  return {
    viewportWidth,
    viewportHeight,
    imageWidth: sourceWidth * scaleX,
    imageHeight: sourceHeight * scaleY,
    offsetX: (sourceWidth / 2 - cropCenterX) * scaleX,
    offsetY: (sourceHeight / 2 - cropCenterY) * scaleY,
  };
}

export interface CroppedStillProps {
  src: string;
  sourceWidth: number;
  sourceHeight: number;
  crop: SourceCrop;
  x?: number;
  y?: number;
  width?: number;
  height?: number;
  radius?: number;
  world?: World;
  framed?: boolean;
  ref?: Reference<Node>;
}

/**
 * Render a source-pixel crop region of a still image inside a clipped rounded panel
 * (for lower-third callouts and detail zoom inserts).
 */
export function CroppedStill({
  src,
  sourceWidth,
  sourceHeight,
  crop,
  x = 0,
  y = 0,
  width,
  height,
  radius = 16,
  world = 'automatest',
  framed = true,
  ref,
}: CroppedStillProps) {
  const th = THEME[world];
  const layout = computeCropLayout(sourceWidth, sourceHeight, crop, width, height);

  return (
    <Node ref={ref} x={x} y={y}>
      <Rect
        width={layout.viewportWidth}
        height={layout.viewportHeight}
        radius={radius}
        clip
        fill={th.panel}
      >
        <Img
          src={src}
          width={layout.imageWidth}
          height={layout.imageHeight}
          x={layout.offsetX}
          y={layout.offsetY}
        />
      </Rect>
      {framed ? (
        <Rect
          width={layout.viewportWidth}
          height={layout.viewportHeight}
          radius={radius}
          stroke={th.accent}
          lineWidth={INSERT_FRAME_WIDTH}
        />
      ) : null}
    </Node>
  );
}
