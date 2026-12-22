import {Rect, Txt, Line, Node} from '@motion-canvas/2d';
import {all, easeOutBack, easeOutCubic, Reference, ThreadGenerator} from '@motion-canvas/core';
import {THEME, World, FONT, MONO, STAGE_W, STAGE_H, springIn} from './kit';
import {FootageInsert, clipTime, InsertRect} from './inserts';

export interface WordToken {
  w: string;
  s: number;
  e: number;
}

export interface AvatarBox {
  cx: number;
  bottom: number;
  h: number;
}

/**
 * Resolve a word-anchored cue time (seconds) from words.json minus leadMs.
 * Never hard-code frame numbers in scenes; derive every cue from spoken words.
 */
export function useCue(words: readonly WordToken[], wordId: string | number, leadMs = 0): number {
  const leadSec = leadMs / 1000;
  if (typeof wordId === 'number') {
    const tok = words[wordId];
    if (!tok) throw new Error(`useCue: word index ${wordId} out of range (len=${words.length})`);
    return Math.max(0, tok.s - leadSec);
  }
  const [rawWord, occStr] = wordId.split('#');
  const needle = rawWord.trim().toLowerCase();
  const occ = occStr ? Math.max(1, Number(occStr)) : 1;
  let seen = 0;
  for (const tok of words) {
    const clean = tok.w.replace(/^[^a-zA-Z0-9]+|[^a-zA-Z0-9]+$/g, '').toLowerCase();
    if (clean === needle) {
      seen += 1;
      if (seen === occ) return Math.max(0, tok.s - leadSec);
    }
  }
  throw new Error(`useCue: word '${wordId}' not found in words.json`);
}

export interface ThemeProviderProps {
  world: World;
  children?: any;
}

/** Provides brand-kit theme context for a scene subtree (no hex literals in components). */
export function ThemeProvider({world, children}: ThemeProviderProps) {
  const th = THEME[world];
  return (
    <Node data-world={world} data-bg={th.bgTop}>
      {children}
    </Node>
  );
}

/** Switches between Automatest and Quantum brand worlds cleanly using THEME tokens. */
export function WorldSwitch({world, children}: ThemeProviderProps) {
  return <ThemeProvider world={world}>{children}</ThemeProvider>;
}

export interface DirectorLayoutProps {
  world: World;
  state: 'S0' | 'S1' | 'S2' | 'S3' | 'S4' | 'S5';
  avatarVisible: boolean;
  avatarBox?: AvatarBox | null;
  children?: any;
}

/**
 * Sole contract node that owns avatar placement metadata and layout state.
 * Per owner decision 2026-12-14, DirectorLayout renders NO visible generator credit;
 * provenance is carried by hidden markers (C2PA, container metadata, invisible watermark).
 */
export function DirectorLayout({world, state, avatarVisible, avatarBox, children}: DirectorLayoutProps) {
  return (
    <ThemeProvider world={world}>
      <Node
        data-director-state={state}
        data-avatar-visible={avatarVisible ? '1' : '0'}
        data-avatar-box={avatarBox ? `${avatarBox.cx},${avatarBox.bottom},${avatarBox.h}` : ''}
      >
        {children}
      </Node>
    </ThemeProvider>
  );
}

export type HitVariant = 'stamp' | 'slam' | 'bounce';

/** Generic kinetic emphasis hit ('stamp' | 'slam' | 'bounce') driven in seconds. */
export function* Hit(target: Reference<Node>, variant: HitVariant = 'stamp', durationSec = 0.25): ThreadGenerator {
  const node = target();
  if (variant === 'stamp') {
    node.opacity(0);
    node.scale(1.22);
    yield* all(node.opacity(1, durationSec * 0.5, easeOutCubic), node.scale(1, durationSec, easeOutCubic));
  } else if (variant === 'slam') {
    node.opacity(0);
    node.scale(1.45);
    yield* all(node.opacity(1, durationSec * 0.4, easeOutCubic), node.scale(1, durationSec, easeOutBack));
  } else {
    yield* springIn(target, Math.round(durationSec * 60), {fromScale: 0.85, slideY: 16});
  }
}

export interface BrollClipProps {
  rect: InsertRect;
  start: number;
  end: number;
  world?: World;
  tag?: string;
  radius?: number;
}

/** Renderer-neutral B-roll clip contract wrapper enforcing the <= 3.0 s clip limit. */
export function BrollClip({rect, start, end, world = 'automatest', tag, radius}: BrollClipProps) {
  clipTime(start, end);
  return <FootageInsert rect={rect} start={start} end={end} world={world} tag={tag} radius={radius} />;
}

export interface NamePlateProps {
  name: string;
  role: string;
  world: World;
  x?: number;
  y?: number;
  ref?: Reference<Rect>;
}

/** Lower-third / name plate keeping >= 64 px side margins and >= 96 px bottom clearance, glyphs >= 40 px. */
export function NamePlate({name, role, world, x = -STAGE_W / 2 + 64, y = STAGE_H / 2 - 140, ref}: NamePlateProps) {
  const th = THEME[world];
  return (
    <Rect
      ref={ref}
      layout
      direction="column"
      x={x}
      y={y}
      offset={[-1, 0]}
      padding={[14, 24]}
      radius={12}
      fill={th.panel}
      stroke={th.accent}
      lineWidth={2}
      gap={4}
    >
      <Txt text={name} fontFamily={FONT} fontWeight={700} fontSize={48} fill={th.ink} />
      <Txt text={role} fontFamily={MONO} fontWeight={500} fontSize={40} fill={th.accent} />
    </Rect>
  );
}

export const LowerThird = NamePlate;

export interface EndCard16x9Props {
  headline: string;
  subline: string;
  world: World;
}

/** 16:9 end card keeping YouTube's bottom-left and bottom-right end-screen zones clear (y <= -120). */
export function EndCard16x9({headline, subline, world}: EndCard16x9Props) {
  const th = THEME[world];
  return (
    <Node>
      <Rect
        layout
        direction="column"
        alignItems="center"
        x={0}
        y={-220}
        padding={[24, 48]}
        radius={16}
        fill={th.panel}
        stroke={th.accent}
        lineWidth={2}
        gap={12}
      >
        <Txt text={headline} fontFamily={FONT} fontWeight={700} fontSize={56} fill={th.ink} />
        <Txt text={subline} fontFamily={MONO} fontWeight={500} fontSize={40} fill={th.accent} />
      </Rect>
    </Node>
  );
}

/** Preview-only safe-zone guide overlay (64 px sides, 48 px top, 96 px YouTube-hosted bottom). */
export function SafeZoneOverlay({world, visible = false}: {world: World; visible?: boolean}) {
  if (!visible) return <Node />;
  const th = THEME[world];
  const left = -STAGE_W / 2 + 64;
  const right = STAGE_W / 2 - 64;
  const top = -STAGE_H / 2 + 48;
  const bottom = STAGE_H / 2 - 96;
  return (
    <Node opacity={0.45}>
      <Line points={[[left, top], [right, top], [right, bottom], [left, bottom], [left, top]]} stroke={th.accent} lineWidth={2} />
    </Node>
  );
}
