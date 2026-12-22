import {Rect, Txt, Line, Node, Circle, Gradient} from '@motion-canvas/2d';
import {
  useTime,
  useThread,
  waitFor,
  all,
  chain,
  linear,
  sequence,
  tween,
  createRef,
  easeOutCubic,
  easeInCubic,
  easeOutBack,
  easeInBack,
  Color,
  Reference,
  ThreadGenerator,
} from '@motion-canvas/core';

// Theme tokens come from the brand kit (../../brand-kit.json). Components never hard-code colours; they read THEME.
import brandKit from '../../../brand-kit.json';
type Palette = {bgTop: string; bgBottom: string; grid: string; ink: string; accent: string; danger: string; panel: string};
export const THEME: {automatest: Palette; quantum: Palette} = {automatest: brandKit.automatest, quantum: brandKit.quantum};
export type World = keyof typeof THEME;
export const FONT = 'IBM Plex Sans';
export const MONO = 'IBM Plex Mono';
export const FPS = 60;
// read lazily: render.ts sets window.__PASS after the project modules are imported
export const getPass = (): string => (window as any).__PASS ?? 'back';
// 'gfx' = graphics-only QA pass (back + front, stage drift frozen, presenter not composited)
// read lazily via getPass(): render.ts sets window.__PASS after project modules are imported
export const isGfx = (): boolean => getPass() === 'gfx';
export const S = (px: number) => px; // 1920x1080 design units
export const STAGE_W = 1920;
export const STAGE_H = 1080;

// Reactive frame-time reader backed by the scene root thread clock (the same signal
// read by useTime()). Capturing the signal once at mount lets draw-time callbacks
// stay pure functions of frame time (chunk-render deterministic) without throwing
// outside the generator thread stack.
export function useSceneTime(): () => number {
  void useTime();
  const clock = useThread().root.time;
  return () => clock();
}

export type NodeTarget<T extends Node = Node> = T | Reference<T>;

function resolveNode<T extends Node>(target: NodeTarget<T>): T {
  return typeof target === 'function' ? target() : target;
}

// wait until an absolute shot time (seconds) on this thread
export function* until(t: number) {
  const dt = t - useTime();
  if (dt > 1e-6) yield* waitFor(dt);
}

export function Stage({world, gridRef}: {world: World; gridRef?: Reference<Node>}) {
  const th = THEME[world];
  const lines = [];
  for (let x = -1040; x <= 1040; x += 80) lines.push(<Line points={[[x, -700], [x, 700]]} stroke={th.grid} lineWidth={1} opacity={0.22} />);
  for (let y = -680; y <= 680; y += 80) lines.push(<Line points={[[-1040, y], [1040, y]]} stroke={th.grid} lineWidth={1} opacity={0.22} />);
  return (
    <Node>
      <Rect width={1920} height={1080} fill={new Gradient({type: 'linear', from: [0, -540], to: [0, 540], stops: [{offset: 0, color: th.bgTop}, {offset: 1, color: th.bgBottom}]})} />
      <Node ref={gridRef}>{lines}</Node>
    </Node>
  );
}

// Spring entrance: scale 0.85 -> 1 with overshoot + opacity fade over 12-18 frames (default 15)
export function* springIn(
  target: NodeTarget,
  frames = 15,
  opts: {fromScale?: number; slideY?: number} = {},
): ThreadGenerator {
  const n = resolveNode(target);
  const clampedFrames = Math.max(12, Math.min(18, Math.round(frames)));
  const dur = clampedFrames / FPS;
  const fromScale = opts.fromScale ?? 0.85;
  const slideY = opts.slideY ?? 0;
  const baseY = n.y();
  n.opacity(0);
  n.scale(fromScale);
  if (slideY !== 0) n.y(baseY + slideY);
  const tasks: ThreadGenerator[] = [
    n.opacity(1, Math.min(dur * 0.65, 10 / FPS), easeOutCubic),
    n.scale(1, dur, easeOutBack),
  ];
  if (slideY !== 0) tasks.push(n.y(baseY, dur, easeOutCubic));
  yield* all(...tasks);
}

// Spring exit: scale 1 -> 0.88 with anticipation + opacity fade out (never a hard cut)
export function* springOut(
  target: NodeTarget,
  frames = 12,
  opts: {toScale?: number; slideY?: number} = {},
): ThreadGenerator {
  const n = resolveNode(target);
  const dur = Math.max(8, Math.round(frames)) / FPS;
  const toScale = opts.toScale ?? 0.88;
  const slideY = opts.slideY ?? 0;
  const baseY = n.y();
  const tasks: ThreadGenerator[] = [
    n.opacity(0, dur, easeInCubic),
    n.scale(toScale, dur, easeInBack),
  ];
  if (slideY !== 0) tasks.push(n.y(baseY + slideY, dur, easeInCubic));
  yield* all(...tasks);
}

// Left-anchored clip-rect wrapper whose inner content stays pinned in parent space while width animates.
export function MaskClip({
  clipRef,
  x = 0,
  y = 0,
  height,
  children,
}: {
  clipRef: Reference<Rect>;
  x?: number;
  y?: number;
  height: number;
  children?: any;
}) {
  return (
    <Rect ref={clipRef} clip x={x} y={y} width={0} height={height} offset={[-1, 0]}>
      <Node x={() => -clipRef().width() / 2}>{children}</Node>
    </Rect>
  );
}

// Clip-rect horizontal reveal from left to right (0 -> targetWidth)
export function* maskWipeIn(
  mask: NodeTarget<Rect>,
  targetWidth: number,
  frames = 15,
): ThreadGenerator {
  const m = resolveNode(mask);
  const dur = Math.max(8, Math.round(frames)) / FPS;
  m.clip(true);
  m.width(0);
  m.opacity(1);
  yield* m.width(targetWidth, dur, easeOutCubic);
}

// Clip-rect horizontal wipe out (current width -> 0, with a soft tail fade so no 1 px sliver lingers)
export function* maskWipeOut(
  mask: NodeTarget<Rect>,
  frames = 12,
): ThreadGenerator {
  const m = resolveNode(mask);
  const dur = Math.max(8, Math.round(frames)) / FPS;
  m.clip(true);
  yield* all(
    m.width(0, dur, easeInCubic),
    chain(waitFor(dur * 0.55), m.opacity(0, dur * 0.45, easeInCubic)),
  );
}

// Staggered entrance for list items (default 4-frame stagger, clamped to 3-5 frames)
export function* staggerIn(
  items: NodeTarget[],
  framesPerItem = 15,
  staggerFrames = 4,
  enter?: (item: NodeTarget, index: number) => ThreadGenerator,
): ThreadGenerator {
  const step = Math.max(3, Math.min(5, Math.round(staggerFrames))) / FPS;
  yield* sequence(
    step,
    ...items.map((item, idx) => (enter ? enter(item, idx) : springIn(item, framesPerItem))),
  );
}

// Staggered exit for list items (default 4-frame stagger)
export function* staggerOut(
  items: NodeTarget[],
  framesPerItem = 12,
  staggerFrames = 4,
  exit?: (item: NodeTarget, index: number) => ThreadGenerator,
): ThreadGenerator {
  const step = Math.max(3, Math.min(5, Math.round(staggerFrames))) / FPS;
  yield* sequence(
    step,
    ...items.map((item, idx) => (exit ? exit(item, idx) : springOut(item, framesPerItem))),
  );
}

export interface ShimmerOptions {
  target: NodeTarget<Txt>;
  world: World;
  span?: number;
  period?: number;
  baseColor?: string;
  highlightColor?: string;
}

export interface IdleOptions {
  driftX?: number;       // px amplitude (6-12 px)
  driftY?: number;       // px amplitude (6-12 px)
  driftPeriod?: number;  // seconds per drift cycle
  breath?: number;       // scale breathing amplitude above 1.00 (0.01-0.02 -> 1.00-1.02)
  breathPeriod?: number; // seconds per breath cycle
  phase?: number;        // phase offset in radians
  shimmer?: ShimmerOptions;
}

// Continuous subtle motion for any held node: slow drift (6-12 px), scale breathing (1.00-1.02),
// and optional moving THEME-gradient shimmer sweep across a Txt node.
export function* idle(
  target: NodeTarget,
  duration: number,
  opts: IdleOptions = {},
): ThreadGenerator {
  if (duration <= 1e-4) return;
  const n = resolveNode(target);
  const baseX = n.x();
  const baseY = n.y();
  const baseScaleX = n.scale.x();
  const baseScaleY = n.scale.y();
  const driftX = opts.driftX ?? 8;
  const driftY = opts.driftY ?? 6;
  const driftPeriod = opts.driftPeriod ?? 4.2;
  const breath = Math.min(0.02, Math.max(0, opts.breath ?? 0.016));
  const breathPeriod = opts.breathPeriod ?? 3.4;
  const phase = opts.phase ?? 0;

  const shimmer = opts.shimmer;
  const shimmerTxt = shimmer ? resolveNode(shimmer.target) : null;
  const shimmerPalette = shimmer ? THEME[shimmer.world] : null;
  const shimmerBase = shimmer?.baseColor ?? shimmerPalette?.ink;
  const shimmerHi = shimmer?.highlightColor ?? shimmerPalette?.accent;
  const shimmerSpan = shimmer?.span ?? 900;
  const shimmerPeriod = shimmer?.period ?? 2.4;

  yield* tween(duration, (_value, t) => {
    const ramp = Math.min(1, t / 0.25);
    const dx = Math.sin((2 * Math.PI * t) / driftPeriod + phase) * driftX * ramp;
    const dy = Math.sin((2 * Math.PI * t) / (driftPeriod * 1.31) + phase + 1.1) * driftY * ramp;
    const breathWave = 0.5 - 0.5 * Math.cos((2 * Math.PI * t) / breathPeriod + phase);
    const s = 1 + breathWave * breath * ramp;
    n.x(baseX + dx);
    n.y(baseY + dy);
    n.scale([baseScaleX * s, baseScaleY * s]);

    if (shimmerTxt && shimmerBase && shimmerHi) {
      const band = 220;
      const u = (t % shimmerPeriod) / shimmerPeriod;
      const cx = -shimmerSpan / 2 - band + u * (shimmerSpan + 2 * band);
      shimmerTxt.fill(
        new Gradient({
          type: 'linear',
          from: [cx - band, -40],
          to: [cx + band, 40],
          stops: [
            {offset: 0, color: shimmerBase},
            {offset: 0.35, color: shimmerBase},
            {offset: 0.5, color: shimmerHi},
            {offset: 0.65, color: shimmerBase},
            {offset: 1, color: shimmerBase},
          ],
        }),
      );
    }
  });
}

// Subtle translucent sheen gradient helper using THEME tokens only (no hex literals)
export function themeSheenGradient(world: World, width = 320, peakAlpha = 0.26) {
  const th = THEME[world];
  const edge = new Color(th.accent).alpha(0);
  const mid = new Color(th.accent).alpha(peakAlpha * 0.65);
  const core = new Color(th.ink).alpha(peakAlpha);
  return new Gradient({
    type: 'linear',
    from: [-width / 2, -60],
    to: [width / 2, 60],
    stops: [
      {offset: 0, color: edge},
      {offset: 0.35, color: mid},
      {offset: 0.5, color: core},
      {offset: 0.65, color: mid},
      {offset: 1, color: edge},
    ],
  });
}

// Keyword pill: <= 5 words, >= 40 px glyphs, high contrast
export function keywordPill(text: string, world: World, x: number, y: number) {
  const th = THEME[world];
  return (
    <Rect layout x={x} y={y} offset={[-1, 0]} padding={[14, 28]} radius={14} fill={th.panel} opacity={0} stroke={th.accent} lineWidth={2}>
      <Txt text={text} fontFamily={FONT} fontWeight={600} fontSize={48} fill={th.ink} />
    </Rect>
  );
}

// Animate a keyword pill over [start, end]: springIn (14 frames) -> subtle idle hold -> springOut (12 frames)
export function* keywordPillLifecycle(
  pill: NodeTarget<Rect>,
  start: number,
  end: number,
  opts: {inFrames?: number; outFrames?: number} = {},
): ThreadGenerator {
  const inFrames = Math.max(12, Math.min(18, Math.round(opts.inFrames ?? 14)));
  const outFrames = Math.max(10, Math.min(16, Math.round(opts.outFrames ?? 12)));
  const inDur = inFrames / FPS;
  const outDur = outFrames / FPS;
  const holdDur = Math.max(0, end - start - inDur - outDur);
  yield* until(start);
  yield* springIn(pill, inFrames, {fromScale: 0.85, slideY: 12});
  if (holdDur > 0.05) {
    yield* idle(pill, holdDur, {driftX: 6, driftY: 4, breath: 0.012, driftPeriod: 3.8, breathPeriod: 3.0});
  }
  yield* until(Math.max(start + inDur, end - outDur));
  yield* springOut(pill, outFrames, {toScale: 0.88, slideY: -8});
}
