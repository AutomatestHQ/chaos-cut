import {makeScene2D, Rect, Txt, Line, Node, Circle} from '@motion-canvas/2d';
import {all, chain, createRef, easeOutCubic, easeOutBack, linear, waitFor} from '@motion-canvas/core';
import {THEME, FONT, getPass, until, Stage} from './kit';
import cues from '../cues/host.json';

// S1 Host: presenter large centre-left (composited from the layered track), one kinetic keyword on the right third
export default makeScene2D(function* (view) {
  const back = createRef<Node>(); const front = createRef<Node>(); const grid = createRef<Node>();
  view.add(<Node ref={back} />); view.add(<Node ref={front} />);
  const PASS = getPass();
  if (PASS === 'front') back().opacity(0); else if (PASS === 'gfx') { /* graphics-only QA pass: back + front, no presenter */ } else { front().opacity(0); view.fill(THEME.automatest.bgBottom); }
  const th = THEME.automatest;
  back().add(<Stage world={'automatest'} gridRef={grid} />);
  back().add(<Circle x={765 - 960} y={60} size={640} stroke={th.grid} lineWidth={4} opacity={0.5} />);
  const k1 = createRef<Txt>(); const k2 = createRef<Txt>(); const strike = createRef<Line>(); const bar = createRef<Rect>();
  front().add(
    <Node x={520} y={-40}>
      <Txt ref={k1} text={'not automation,'} y={-90} fontFamily={FONT} fontWeight={600} fontSize={72} fill={th.ink} opacity={0} />
      <Line ref={strike} points={[[-250, -86], [250, -86]]} stroke={th.danger} lineWidth={10} end={0} />
      <Txt ref={k2} text={'babysitting.'} y={40} fontFamily={FONT} fontWeight={700} fontSize={112} fill={th.accent} opacity={0} scale={0.9} />
      <Rect ref={bar} y={130} width={0} height={8} radius={4} fill={th.accent} />
    </Node>,
  );
  const END = cues.t1 - cues.t0;
  const at = (p: string) => cues.words.find(w => w.w.toLowerCase().startsWith(p))!.s;
  yield* all(
    grid().y(80 * END / 12, END, linear),
    chain(until(at('automation') - 0.18), k1().opacity(1, 0.2), until(at('babysitting') - 0.35), strike().end(1, 0.25, easeOutCubic)),
    chain(until(at('babysitting') - 0.18), all(k2().opacity(1, 0.2), k2().scale(1, 0.35, easeOutBack), bar().width(520, 0.4, easeOutCubic))),
    chain(until(END - 1e-3), waitFor(1e-3)),
  );
});
