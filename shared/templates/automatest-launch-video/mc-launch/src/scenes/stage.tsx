import {Rect, Line, Node, Circle, Gradient, blur} from '@motion-canvas/2d';
import {useTime, useRandom, Reference} from '@motion-canvas/core';
import {THEME, World, isGfx, STAGE_W, STAGE_H, useSceneTime} from './kit';

export const NEAR_GRID_PERIOD = 80;
export const FAR_GRID_PERIOD = 160;
export const NEAR_GRID_OPACITY = 0.2;
export const FAR_GRID_OPACITY = NEAR_GRID_OPACITY * 0.4; // 40 % of near grid
export const NEAR_GRID_SPEED = NEAR_GRID_PERIOD / 12; // px/s
export const FAR_GRID_SPEED = NEAR_GRID_SPEED * 0.5; // half speed
export const PARTICLE_COUNT = 56; // sparse upward flow (40-80 dots)

const PARTICLE_HALF_W = STAGE_W / 2 + 20;
const PARTICLE_HALF_H = STAGE_H / 2 + 40;

type LightFieldSpec = {
  cx: number;
  cy: number;
  ax: number;
  ay: number;
  tx: number; // Lissajous X period (8-14 s)
  ty: number; // Lissajous Y period (8-14 s)
  px: number;
  py: number;
  size: number;
  blurRadius: number;
  opacity: number;
  token: 'accent' | 'grid';
};

const LIGHT_FIELDS: readonly LightFieldSpec[] = [
  {cx: -440, cy: -180, ax: 220, ay: 130, tx: 11, ty: 13, px: 0.4, py: 1.1, size: 780, blurRadius: 120, opacity: 0.09, token: 'accent'},
  {cx: 460, cy: 170, ax: 240, ay: 150, tx: 12, ty: 9, px: 2.1, py: 0.6, size: 920, blurRadius: 135, opacity: 0.14, token: 'grid'},
  {cx: 40, cy: -210, ax: 260, ay: 140, tx: 14, ty: 10, px: 3.7, py: 2.4, size: 680, blurRadius: 115, opacity: 0.07, token: 'accent'},
];

const WORLD_SEED: Record<World, number> = {
  automatest: 4101,
  quantum: 7309,
};

function wrapRange(value: number, min: number, max: number): number {
  const span = max - min;
  return ((((value - min) % span) + span) % span) + min;
}

export interface AnimatedStageProps {
  world: World;
  drift?: number;
  seed?: number;
  ref?: Reference<Node>;
}

/**
 * Animated brand backdrop for both Automatest and Quantum worlds:
 *  - brand gradient from THEME (brand-kit.json tokens only)
 *  - 3 soft blurred light fields on slow 8-14 s Lissajous paths
 *  - two-depth parallax grid (far grid 160 px period, 40 % opacity, half speed)
 *  - sparse upward particle flow (56 dots, seeded with useRandom)
 *
 * Every motion term is a pure function of scene frame time multiplied by `driftScale`.
 * When `isGfx()` is true or `drift === 0`, `driftScale` is 0 and all motion freezes.
 */
export function AnimatedStage({world, drift, seed, ref}: AnimatedStageProps) {
  const th = THEME[world];
  // Freeze all background motion during the graphics-only QA pass or when drift=0.
  const driftScale = isGfx() ? 0 : (drift ?? 1);
  // Confirm generator context via useTime() and bind to the root scene clock for draw-time purity.
  void useTime();
  const clock = useSceneTime();

  // Far parallax grid (160 px period, 40 % of near opacity, half speed).
  const farLines = [];
  for (let x = -1280; x <= 1280; x += FAR_GRID_PERIOD) {
    farLines.push(<Line points={[[x, -800], [x, 800]]} stroke={th.grid} lineWidth={1} opacity={FAR_GRID_OPACITY} />);
  }
  for (let y = -800; y <= 800; y += FAR_GRID_PERIOD) {
    farLines.push(<Line points={[[-1280, y], [1280, y]]} stroke={th.grid} lineWidth={1} opacity={FAR_GRID_OPACITY} />);
  }

  // Near parallax grid (80 px period, full opacity and speed).
  const nearLines = [];
  for (let x = -1120; x <= 1120; x += NEAR_GRID_PERIOD) {
    nearLines.push(<Line points={[[x, -720], [x, 720]]} stroke={th.grid} lineWidth={1} opacity={NEAR_GRID_OPACITY} />);
  }
  for (let y = -720; y <= 720; y += NEAR_GRID_PERIOD) {
    nearLines.push(<Line points={[[-1120, y], [1120, y]]} stroke={th.grid} lineWidth={1} opacity={NEAR_GRID_OPACITY} />);
  }

  // Deterministic upward-drifting particle field (40-80 small dots).
  const rnd = useRandom(seed ?? WORLD_SEED[world]);
  const particles = [];
  for (let i = 0; i < PARTICLE_COUNT; i++) {
    const x0 = rnd.nextFloat(-PARTICLE_HALF_W, PARTICLE_HALF_W);
    const y0 = rnd.nextFloat(-PARTICLE_HALF_H, PARTICLE_HALF_H);
    const size = rnd.nextFloat(3, 7);
    const vy = rnd.nextFloat(14, 34);
    const sway = rnd.nextFloat(6, 18);
    const swayPeriod = rnd.nextFloat(8, 14);
    const phase = rnd.nextFloat(0, Math.PI * 2);
    const opacity = rnd.nextFloat(0.12, 0.34);
    const fill = rnd.nextFloat(0, 1) < 0.35 ? th.accent : th.ink;

    particles.push(
      <Circle
        size={size}
        fill={fill}
        opacity={opacity}
        x={() => x0 + sway * Math.sin((2 * Math.PI * clock() * driftScale) / swayPeriod + phase)}
        y={() => wrapRange(y0 - clock() * vy * driftScale, -PARTICLE_HALF_H, PARTICLE_HALF_H)}
      />,
    );
  }

  return (
    <Rect ref={ref} width={STAGE_W} height={STAGE_H} clip>
      {/* Brand linear gradient */}
      <Rect
        width={STAGE_W}
        height={STAGE_H}
        fill={
          new Gradient({
            type: 'linear',
            from: [0, -STAGE_H / 2],
            to: [0, STAGE_H / 2],
            stops: [
              {offset: 0, color: th.bgTop},
              {offset: 1, color: th.bgBottom},
            ],
          })
        }
      />

      {/* Soft drifting light fields on slow Lissajous orbits (8-14 s) */}
      <Node>
        {LIGHT_FIELDS.map(lf => (
          <Circle
            size={lf.size}
            fill={th[lf.token]}
            opacity={lf.opacity}
            filters={[blur(lf.blurRadius)]}
            x={() => lf.cx + lf.ax * Math.sin((2 * Math.PI * clock() * driftScale) / lf.tx + lf.px)}
            y={() => lf.cy + lf.ay * Math.cos((2 * Math.PI * clock() * driftScale) / lf.ty + lf.py)}
          />
        ))}
      </Node>

      {/* Far parallax grid (160 px period, 40 % opacity, half speed) */}
      <Node
        x={() => (clock() * FAR_GRID_SPEED * 0.5 * driftScale) % FAR_GRID_PERIOD}
        y={() => (clock() * FAR_GRID_SPEED * driftScale) % FAR_GRID_PERIOD}
      >
        {farLines}
      </Node>

      {/* Near parallax grid (80 px period) */}
      <Node
        x={() => (clock() * NEAR_GRID_SPEED * 0.5 * driftScale) % NEAR_GRID_PERIOD}
        y={() => (clock() * NEAR_GRID_SPEED * driftScale) % NEAR_GRID_PERIOD}
      >
        {nearLines}
      </Node>

      {/* Sparse upward particle flow */}
      <Node>{particles}</Node>
    </Rect>
  );
}
