/// <reference types="vite/client" />
import {makeScene2D, Rect, Txt, Line, Node, Circle, Img} from '@motion-canvas/2d';
import {all, chain, createRef, easeOutCubic, easeInCubic, easeOutBack, linear, useRandom, waitFor, sequence, Reference} from '@motion-canvas/core';
import {
  THEME,
  FONT,
  FPS,
  getPass,
  isGfx,
  until,
  Stage,
  MaskClip,
  springIn,
  maskWipeIn,
  maskWipeOut,
  staggerOut,
  idle,
  themeSheenGradient,
  keywordPill,
  keywordPillLifecycle,
} from './kit';
import cues from '../cues/reveal.json';
import lockupDark from '../assets/chaosengine-lockup-dark.svg';

const LEAD = 0.18; // graphics lead the spoken word
const word = (prefix: string, after = 0, optional = false) => {
  const w = cues.words.find(w => w.s >= after && w.w.toLowerCase().replace(/[^a-z-]/g, '').startsWith(prefix));
  if (!w && optional) return 1e9;
  if (!w) throw new Error('cue word not found: ' + prefix);
  return w!.s;
};
const st = (id: string) => cues.states.find(s => s.id === id)!;

export default makeScene2D(function* (view) {
  const back = createRef<Node>(); const front = createRef<Node>();
  const s3 = createRef<Node>(); const s5 = createRef<Node>(); const s2 = createRef<Node>();
  const g3 = createRef<Node>(); const g2 = createRef<Node>();
  view.add(<Node ref={back} />); view.add(<Node ref={front} />);
  const PASS = getPass();
  if (PASS === 'front') back().opacity(0);
  else if (PASS === 'gfx') { view.fill(THEME.quantum.bgBottom); /* graphics-only QA pass: back + front, no presenter */ }
  else { front().opacity(0); view.fill(THEME.quantum.bgBottom); }
  const DRIFT = isGfx() ? 0 : 1; // graphics-only QA pass: stage drift frozen

  // ---------- S3: community converges (Automatest world) ----------
  const rnd = useRandom(58);
  const core = createRef<Circle>();
  const nodes: Circle[] = []; const links: Line[] = [];
  const s3Root = <Node ref={s3}><Stage world={'automatest'} gridRef={g3} /></Node> as Node;
  back().add(s3Root);
  for (let i = 0; i < 30; i++) {
    const a = (i / 30) * Math.PI * 2 + rnd.nextFloat(-0.08, 0.08);
    const r = rnd.nextFloat(330, 470);
    const x = Math.cos(a) * r * 1.55, y = Math.sin(a) * r * 0.95;
    const l = new Line({points: [[x, y], [0, 0]], stroke: THEME.automatest.grid, lineWidth: 3, end: 0, opacity: 0.85});
    const c = new Circle({x, y, size: rnd.nextFloat(18, 30), fill: THEME.automatest.grid, stroke: THEME.automatest.ink, lineWidth: 2, scale: 0});
    links.push(l); nodes.push(c); s3().add(l);
  }
  nodes.forEach(c => s3().add(c));
  s3().add(<Circle ref={core} size={120} fill={THEME.automatest.accent} scale={0} />);

  // ---------- S5: ChaosEngine lockup (Quantum world, flat, no glow, parallax + shimmer + animated exit) ----------
  const wipe = createRef<Rect>(); const scan = createRef<Rect>(); const lock = createRef<Img>();
  const revealMask = createRef<Node>(); const idle5 = createRef<Node>();
  const orbit5 = createRef<Circle>(); const orbit5b = createRef<Circle>(); const orbitSpin = createRef<Node>();
  const under5 = createRef<Line>(); const urun = createRef<Circle>();
  const parallaxFar = createRef<Node>(); const parallaxNear = createRef<Node>();
  const shimmer5 = createRef<Rect>();
  const farLines = [];
  for (let x = -1040; x <= 1040; x += 120) farLines.push(<Line points={[[x, -640], [x, 640]]} stroke={THEME.quantum.grid} lineWidth={1} opacity={0.14} />);
  for (let y = -600; y <= 600; y += 120) farLines.push(<Line points={[[-1040, y], [1040, y]]} stroke={THEME.quantum.grid} lineWidth={1} opacity={0.14} />);

  back().add(
    <Node ref={s5} opacity={0}>
      <Rect width={1920} height={1080} fill={THEME.quantum.bgBottom} />
      <Node ref={parallaxFar}>{farLines}</Node>
      <Node ref={parallaxNear}>
        <Circle x={-640} y={-280} size={220} stroke={THEME.quantum.grid} lineWidth={2} opacity={0.22} />
        <Circle x={680} y={260} size={180} stroke={THEME.quantum.accent} lineWidth={2} opacity={0.18} />
      </Node>
      <Node ref={revealMask}>{/* mask draw-on left to right: the cover is anchored at its right edge and shrinks to 0 */}
        <Img ref={lock} src={lockupDark} width={1500} />
        <Rect clip width={1500} height={420}>
          <Rect ref={shimmer5} x={-960} width={340} height={460} rotation={12} fill={themeSheenGradient('quantum', 340, 0.24)} opacity={0} />
        </Rect>
        <Rect ref={wipe} x={770} offset={[1, 0]} width={1540} height={800} fill={THEME.quantum.bgBottom} />
      </Node>
      <Node ref={idle5}>
        <Node ref={orbitSpin}><Circle ref={orbit5} x={820} size={80} fill={THEME.quantum.accent} opacity={0} /><Circle ref={orbit5b} x={-820} size={80} fill={THEME.quantum.accent} opacity={0} /></Node>
        <Line ref={under5} points={[[-560, 0], [560, 0]]} y={250} stroke={THEME.quantum.accent} lineWidth={4} end={0} opacity={0.9} />
        <Circle ref={urun} x={-560} y={250} size={30} fill={THEME.quantum.accent} opacity={0} />
      </Node>
      <Rect ref={scan} x={-770} width={3} height={560} fill={THEME.quantum.accent} opacity={0} />
    </Node>,
  );

  // ---------- S2: portable / provider-neutral / working contract (Quantum world; B9 loop is its own S4 shot) ----------
  const labels = ['portable', 'provider-neutral', 'working contract'];
  const maskWidths = [620, 960, 1020];
  const ws = labels.map(() => createRef<Txt>());
  const wMasks = labels.map(() => createRef<Rect>());
  const words2 = createRef<Node>();
  const halo = createRef<Circle>();
  const idle2 = createRef<Circle>(); const idle2spin = createRef<Node>(); const idle2b = createRef<Circle>();

  back().add(
    <Node ref={s2} opacity={0}>
      <Stage world={'quantum'} gridRef={g2} />
      <Circle ref={halo} x={610} y={110} size={560} stroke={THEME.quantum.grid} lineWidth={4} opacity={0.55} />
      <Node x={610} y={110}><Node ref={idle2spin}><Circle ref={idle2b} y={280} size={64} fill={THEME.quantum.accent} opacity={0} /><Circle ref={idle2} y={-280} size={64} fill={THEME.quantum.accent} opacity={0} /></Node></Node>
      <Node ref={words2}>
        {labels.map((t, i) => (
          <MaskClip clipRef={wMasks[i]} x={-860} y={-200 + i * 190} height={156}>
            <Txt
              ref={ws[i]}
              text={t}
              x={0}
              y={14}
              offset={[-1, 0]}
              fontFamily={FONT}
              fontWeight={600}
              fontSize={i === 1 ? 104 : 112}
              fill={THEME.quantum.ink}
            />
          </MaskClip>
        ))}
      </Node>
    </Node>,
  );

  // Keyword pills in front pass: left = 960 - 864 = 96 px (>= 48 px), y = 370 -> bottom margin >= 115 px (>= 96 px)
  const kw = cues.keywords.map(k => keywordPill(k.text, k.start < st('B8a').start ? 'automatest' : 'quantum', -864, 370) as Rect);
  kw.forEach(k => front().add(k));

  const T5 = st('B8a').start;
  const T2 = st('B8b').start;
  const END = cues.t1 - cues.t0;

  // S5 timing: draw-on (0.60 s) -> parallax + shimmer + idle hold -> animated shrink-and-slide exit into S2 (10 frames)
  const S5_DRAW = 0.6;
  const S5_EXIT_FRAMES = 10;
  const S5_EXIT_DUR = S5_EXIT_FRAMES / FPS;
  const S5_EXIT_AT = Math.max(T5 + S5_DRAW, T2 - S5_EXIT_DUR);
  const S5_HOLD_DUR = Math.max(0, S5_EXIT_AT - (T5 + S5_DRAW));

  // S2 stack timing: cued on spoken words, animated exit finishes on the last frame (END)
  const STACK_EXIT_FRAMES = 14;
  const STACK_STAGGER_FRAMES = 4;
  const STACK_EXIT_TOTAL = (STACK_EXIT_FRAMES + STACK_STAGGER_FRAMES * (labels.length - 1)) / FPS;
  const STACK_EXIT_AT = Math.max(T2 + 0.6, END - STACK_EXIT_TOTAL);

  const rawPortable = word('portable', 0, true);
  const rawProvider = word('provider', 0, true);
  const rawContract = word('contract', 0, true);
  const tPortable = Math.max(T2, rawPortable < END ? rawPortable - LEAD : T2);
  const tProvider = Math.max(tPortable + 4 / FPS, rawProvider < END ? rawProvider - LEAD : T2 + 4 / FPS);
  const tContract = Math.min(
    STACK_EXIT_AT - 0.35,
    Math.max(tProvider + 8 / FPS, rawContract < END ? rawContract - LEAD : T2 + 1.2),
  );
  const S2_IDLE_DUR = Math.max(0, STACK_EXIT_AT - T2);
  const SHIMMER2_AT = tContract + 14 / FPS;
  const SHIMMER2_DUR = Math.max(0, STACK_EXIT_AT - SHIMMER2_AT);

  yield* all(
    // stage drift (seamless: grid period 80 px; frozen on gfx pass via DRIFT = 0)
    g3().y(DRIFT * 80 * END / 12, END, linear),
    g2().y(DRIFT * 80 * END / 12, END, linear),

    // S3 build & convergence (Automatest world)
    sequence(0.02, ...links.map(l => l.end(1, 0.45, easeOutCubic))),
    sequence(0.02, ...nodes.map(n => n.scale(1, 0.35, easeOutBack))),
    chain(
      until(0.35),
      springIn(core, 15, {fromScale: 0.85}),
      all(
        ...nodes.map(n => n.position(n.position().scale(0.35), 0.75, easeInCubic)),
        ...links.map(l => l.opacity(0, 0.75)),
      ),
      idle(core, Math.max(0, T5 - 1.35), {driftX: 6, driftY: 6, breath: 0.02, driftPeriod: 2.4, breathPeriod: 1.8}),
    ),

    // Hard cut to S5 on "Chaos" -> draw-on -> parallax + shimmer + idle hold -> animated shrink-and-slide exit
    chain(
      until(T5 - 1e-3),
      all(s3().opacity(0, 0), s5().opacity(1, 0)),
      all(wipe().width(0, S5_DRAW, easeOutCubic), scan().opacity(1, 0.05), scan().x(770, S5_DRAW, easeOutCubic)),
      all(
        scan().opacity(0, 0.12),
        orbit5().opacity(1, 0.2),
        orbit5b().opacity(1, 0.2),
        under5().end(1, 0.9, easeOutCubic),
        urun().opacity(1, 0.2),
        urun().x(560, 1.1, easeOutCubic),
        idle(revealMask, S5_HOLD_DUR, {driftX: 8, driftY: 6, breath: 0.018, driftPeriod: 3.6, breathPeriod: 2.8}),
      ),
      // Animated logo exit: shrink and slide left toward the S2 text stack (match-move, never a hard cut)
      until(S5_EXIT_AT),
      all(
        revealMask().scale(0.45, S5_EXIT_DUR, easeInCubic),
        revealMask().position([-480, -40], S5_EXIT_DUR, easeInCubic),
        idle5().opacity(0, S5_EXIT_DUR, easeInCubic),
      ),
    ),

    // S5 parallax depth layers + orbiting accent dots + moving shimmer sweep across the lockup
    chain(
      until(T5),
      all(
        parallaxFar().position([-28, -15], T2 - T5, linear),
        parallaxNear().position([64, 30], T2 - T5, linear),
        orbitSpin().rotation(360 * (T2 - T5) / 0.9, T2 - T5, linear),
      ),
    ),
    chain(
      until(T5 + S5_DRAW),
      shimmer5().opacity(1, 6 / FPS, easeOutCubic),
      shimmer5().x(960, Math.max(0.6, S5_HOLD_DUR * 0.55), easeOutCubic),
      shimmer5().x(-960, 0),
      shimmer5().x(960, Math.max(0.5, S5_HOLD_DUR * 0.42), easeOutCubic),
      shimmer5().opacity(0, 6 / FPS, easeInCubic),
    ),

    // 8-frame (6-10 frame) cross-transition from S5 to S2 + word-cued maskWipeIn entrances + staggered maskWipeOut exit
    chain(
      until(T2 - 1e-3),
      all(s5().opacity(0, 8 / 60), s2().opacity(1, 8 / 60), idle2().opacity(1, 0.25), idle2b().opacity(1, 0.25)),
    ),
    // Stack line 0: "portable"
    chain(
      until(tPortable),
      all(
        maskWipeIn(wMasks[0], maskWidths[0], 14),
        ws[0]().y(0, 14 / FPS, easeOutCubic),
        ws[0]().fill(THEME.quantum.accent, 14 / FPS, easeOutCubic),
      ),
    ),
    // Stack line 1: "provider-neutral"
    chain(
      until(tProvider),
      all(
        maskWipeIn(wMasks[1], maskWidths[1], 14),
        ws[1]().y(0, 14 / FPS, easeOutCubic),
        ws[1]().fill(THEME.quantum.accent, 14 / FPS, easeOutCubic),
        ws[0]().fill(THEME.quantum.ink, 12 / FPS, easeOutCubic),
        ws[0]().opacity(0.68, 12 / FPS, easeOutCubic),
      ),
    ),
    // Stack line 2: "working contract"
    chain(
      until(tContract),
      all(
        maskWipeIn(wMasks[2], maskWidths[2], 14),
        ws[2]().y(0, 14 / FPS, easeOutCubic),
        ws[2]().fill(THEME.quantum.accent, 14 / FPS, easeOutCubic),
        ws[1]().fill(THEME.quantum.ink, 12 / FPS, easeOutCubic),
        ws[1]().opacity(0.68, 12 / FPS, easeOutCubic),
      ),
    ),
    // S2 hold idle motion (continuous drift + breathing on stack; moving THEME shimmer on active contract line)
    chain(
      until(T2),
      idle(words2, S2_IDLE_DUR, {driftX: 8, driftY: 6, breath: 0.016, driftPeriod: 3.8, breathPeriod: 3.2}),
    ),
    chain(
      until(SHIMMER2_AT),
      idle(ws[2], SHIMMER2_DUR, {
        driftX: 0,
        driftY: 0,
        breath: 0,
        shimmer: {
          target: ws[2],
          world: 'quantum',
          span: 960,
          period: 1.9,
          baseColor: THEME.quantum.accent,
          highlightColor: THEME.quantum.ink,
        },
      }),
    ),
    // Animated staggered exit of the text stack finishing cleanly on the last frame (END)
    chain(
      until(STACK_EXIT_AT),
      all(
        staggerOut(
          [wMasks[2], wMasks[1], wMasks[0]],
          STACK_EXIT_FRAMES,
          STACK_STAGGER_FRAMES,
          m => maskWipeOut(m as Reference<Rect>, STACK_EXIT_FRAMES),
        ),
        chain(waitFor(Math.max(0, STACK_EXIT_TOTAL - 10 / FPS)), all(halo().opacity(0, 10 / FPS, easeInCubic), idle2().opacity(0, 10 / FPS, easeInCubic), idle2b().opacity(0, 10 / FPS, easeInCubic))),
      ),
    ),

    // Continuous S2 halo idle motion + accent orbit through the entire S2 hold
    chain(until(T2), idle2spin().rotation(360 * (END - T2) / 5.5, END - T2, linear)),
    chain(until(T2), idle(halo, Math.max(0, END - T2), {driftX: 6, driftY: 6, breath: 0.02, driftPeriod: 4.4, breathPeriod: 3.0, phase: 1.2})),

    // Keyword pills (front pass): springIn -> idle hold -> springOut (never a hard cut)
    ...cues.keywords.map((k, i) => keywordPillLifecycle(kw[i], k.start, k.end)),

    // Anchor exact shot end
    chain(until(END - 1e-3), waitFor(1e-3)),
  );
});
