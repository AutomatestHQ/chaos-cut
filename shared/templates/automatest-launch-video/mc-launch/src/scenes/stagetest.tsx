import {makeScene2D, Node} from '@motion-canvas/2d';
import {createRef, all, chain, easeOutCubic} from '@motion-canvas/core';
import {AnimatedStage} from './stage';
import {FootageInsert, CaptureInsert} from './inserts';
import {getPass, until} from './kit';

// Preview scene for QA of the animated stage and panel-only insert chrome (not a delivery shot).
// 0-4 s Automatest stage, 4-8 s Quantum stage, 8-11 s footage panel frame, 11-15 s capture frame (30x tag).
// The footage and capture video pixels inside the rects are pasted frame-exactly by composite.py.
export default makeScene2D(function* (view) {
  const back = createRef<Node>();
  const front = createRef<Node>();
  const a = createRef<Node>();
  const q = createRef<Node>();
  const f = createRef<Node>();
  const c = createRef<Node>();

  view.add(<Node ref={back} />);
  view.add(<Node ref={front} />);
  const pass = getPass();
  if (pass === 'front') {
    back().opacity(0);
  } else if (pass !== 'gfx') {
    front().opacity(0);
  }

  back().add(<Node ref={a}><AnimatedStage world={'automatest'} /></Node>);
  back().add(<Node ref={q} opacity={0}><AnimatedStage world={'quantum'} /></Node>);

  front().add(
    <FootageInsert
      ref={f}
      rect={[320, 180, 1280, 720]}
      start={8}
      end={11}
      world={'quantum'}
    />,
  );
  front().add(
    <CaptureInsert
      ref={c}
      rect={[280, 158, 1360, 765]}
      rate={30}
      world={'quantum'}
    />,
  );
  f().opacity(0);
  c().opacity(0);

  yield* all(
    chain(until(4), all(a().opacity(0, 0.3), q().opacity(1, 0.3))),
    chain(until(8), all(f().opacity(1, 0.25), f().scale(0.94, 0).to(1, 0.4, easeOutCubic))),
  );
  yield* until(11);
  yield* all(f().opacity(0, 0.2), c().opacity(1, 0.25));
  yield* until(15);
});
