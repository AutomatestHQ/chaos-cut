// Composition: COLD OPEN (no voice) -> presenter timeline (shots, captions over speech only, voice, BGM, SFX, all PRESENTER-relative) -> end card.
// The timeline is DATA: public/data/storyboard.json (see storyboard.example.json). The same file and layout.ts feed export_overlays.ts,
// so overlays.json / captions.json / plan.json describe exactly what renders. Times are seconds on the presenter (edited) timeline.
// Passes (render_short.sh renders all three): full (default) | clean (overlays:false, for the face keep-out pixel diff) |
// alpha (pass:"alpha": black frame, each presenter shot drawn from its matte "alpha" with the SAME PresenterFrame placement, nothing else)
// = the presenter alpha in final-frame coordinates for the face keep-out, framing-stability and split-headroom gates.
import React from "react";
import { AbsoluteFill, Audio, Img, OffthreadVideo, Sequence, interpolate, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import words from "../public/data/words.json";
import storyboard from "../public/data/storyboard.json";
import { ensureFonts } from "./fonts";
import { COLOR, f, FPS, H, SPLIT } from "./theme";
import { PhraseCaption, buildChunks, WordToken } from "./PhraseCaption";
import { SpriteTrack } from "./PixelCharacter";
import { appearances } from "./spriteMotion.ts";
import { PresenterFrame } from "./PresenterFrame";
import { CalloutDock } from "./CalloutDock";
import { EndCard } from "./EndCard";
import { ColdOpen, COLD_FRAMES } from "./ColdOpen";
import { presenterStartFrame, sfxDurationFrames, spriteCornerForAppearance, totalFrames, type Shot, type Storyboard } from "./layout.ts";

ensureFonts();
const SB = storyboard as unknown as Storyboard;
if (SB.cold_frames !== COLD_FRAMES) throw new Error(`storyboard cold_frames ${SB.cold_frames} != ColdOpen COLD_FRAMES ${COLD_FRAMES}`);
export const SPEECH_FRAMES = SB.speech_frames;   // round(edited voice seconds * FPS); build_edit.py prints "expected total"
export const OUTRO_FRAMES = SB.outro_frames;     // end card AFTER the last spoken word
export const TOTAL_FRAMES = totalFrames(SB);
const WORDS = (words as any).words as WordToken[];
const CHUNKS = buildChunks(WORDS, SB.groups, SPEECH_FRAMES / FPS);
const containBroll: React.CSSProperties = { width: "100%", height: "100%", objectFit: "contain", backgroundColor: COLOR.bg };

const BrollPlate: React.FC<{ src: string; frames?: string }> = ({ src, frames }) => {
  const frame = useCurrentFrame();
  if (frames) {
    const name = `f_${String(frame + 1).padStart(6, "0")}.png`;
    return <Img src={staticFile(`${frames}/${name}`)} style={containBroll} />;
  }
  return <OffthreadVideo src={staticFile(src)} muted style={containBroll} />;
};

const SplitEnergyOverlay: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const pulseX = ((frame * 26) % 1360) - 240;
  const enterOp = interpolate(frame, [0, 3, 9], [0.85, 0.55, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const swipeX = interpolate(frame, [0, 9], [-400, 1200], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <>
      {enterOp > 0.01 && (
        <AbsoluteFill style={{ top: SPLIT.bottom, height: H - SPLIT.bottom, overflow: "hidden", pointerEvents: "none" }}>
          <div style={{ position: "absolute", left: swipeX, top: 64, width: 420, height: 6, background: "linear-gradient(90deg, transparent, #38BDF8, #FFFFFF, transparent)", opacity: enterOp }} />
          <div style={{ position: "absolute", left: swipeX - 180, top: 185, width: 320, height: 5, background: `linear-gradient(90deg, transparent, ${COLOR.gold}, transparent)`, opacity: enterOp }} />
          <div style={{ position: "absolute", left: swipeX + 90, top: 340, width: 360, height: 5, background: `linear-gradient(90deg, transparent, ${COLOR.primary}, transparent)`, opacity: enterOp }} />
        </AbsoluteFill>
      )}
      <div style={{ position: "absolute", left: 0, right: 0, top: SPLIT.bottom - 4, height: 8, backgroundColor: COLOR.primary, boxShadow: `0 2px 0 ${COLOR.shadow}, 0 0 14px rgba(56,189,248,0.65)`, overflow: "hidden" }}>
        <div style={{ position: "absolute", left: pulseX, top: 0, width: 260, height: 8,
          background: `linear-gradient(90deg, transparent, #38BDF8, ${COLOR.gold}, #38BDF8, transparent)`,
          opacity: 0.78 + 0.18 * Math.sin((frame / fps) * Math.PI * 3) }} />
      </div>
    </>
  );
};

const ShotView: React.FC<{ s: Shot; alpha: boolean }> = ({ s, alpha }) => {
  const st = f(s.from), take = alpha ? s.alpha : s.src;
  const rawShot = s as unknown as Record<string, unknown>;
  if (rawShot.freezeStill != null || rawShot.freezeAlpha != null || rawShot.freezeAtFrame !== undefined) {
    throw new Error(`presenter shot at ${s.from}s declares a presenter freeze hold (zero-freeze rule: cut cleanly on the last live moving frame)`);
  }
  if (alpha && (s.layout === "presenter" || s.layout === "split") && !s.alpha) throw new Error(`presenter shot at ${s.from}s has no alpha (matte of the same take)`);
  const presenter = take ? <PresenterFrame src={take} trimBefore={s.trimBefore === false ? 0 : st} zoom={s.zoom}
    style={s.layout === "split" ? { top: SPLIT.top, height: SPLIT.bottom - SPLIT.top, bottom: "auto" } : undefined} /> : null;
  if (s.layout === "presenter") return presenter;
  if (s.layout === "split") return <>{presenter}{!alpha && s.broll ? <AbsoluteFill style={{ top: SPLIT.bottom, height: H - SPLIT.bottom, backgroundColor: COLOR.bg, overflow: "hidden" }}><BrollPlate src={s.broll} frames={s.brollFrames} /></AbsoluteFill> : null}{!alpha ? <SplitEnergyOverlay /> : null}</>;
  if (alpha) return null;   // B-roll and end card hold no presenter
  if (s.layout === "broll" && s.broll) return <AbsoluteFill style={{ backgroundColor: COLOR.bg }}><BrollPlate src={s.broll} frames={s.brollFrames} /></AbsoluteFill>;
  if (s.layout === "endcard") return <EndCard ctaQuestion={SB.cta_question} />;
  return null;
};

export const Short: React.FC<{ guide?: boolean; overlays?: boolean; pass?: "full" | "clean" | "alpha" | "overlays"; subtitlesOnly?: boolean }> = ({ overlays = true, pass = "full", subtitlesOnly = false }) => {
  const alpha = pass === "alpha", overlayOnly = pass === "overlays", showBase = !alpha && !overlayOnly;
  const ov = (overlays && pass === "full") || overlayOnly;
  const end = SPEECH_FRAMES + OUTRO_FRAMES;
  const bgmVol = (fr: number) => (SB.duck.some(([a, b]) => fr >= f(a) && fr < f(b)) ? 0 : 0.8 * interpolate(fr, [end - 24, end - 1], [1, 0], { extrapolateLeft: "clamp" }));
  return (
    <AbsoluteFill style={{ backgroundColor: alpha ? "#000" : overlayOnly ? "transparent" : COLOR.bg }}>
      {showBase && <Sequence from={0} durationInFrames={COLD_FRAMES} name="cold-open"><ColdOpen title={SB.title} badge={SB.badge} /></Sequence>}
      {/* BGM runs from frame 0 (the cold open is not silent: the QA silence gate caught a 2.9 s dead start on the real render); bgmVol takes presenter-relative frames */}
      {showBase && <Audio src={staticFile("audio/bgm.wav")} volume={(fr) => bgmVol(fr - presenterStartFrame(SB))} />}
      <Sequence from={presenterStartFrame(SB)} name="presenter">   {/* overlap = the cross-zoom; everything inside is presenter-relative */}
        {!overlayOnly && SB.shots.map((s, i) => (
          <Sequence key={i} from={f(s.from)} durationInFrames={f(s.to) - f(s.from)} name={`shot${i + 1}`}>
            <ShotView s={s} alpha={alpha} />
          </Sequence>
        ))}
        {/* presenter sprite: one track per contiguous run of shots with pixel, so it pops in once, holds, and pops out once */}
        {ov && !subtitlesOnly && appearances(SB.shots, FPS).map((a, idx) => {
          const from = f(a.shots[0].from), len = f(a.shots[a.shots.length - 1].to) - from;
          const corner = spriteCornerForAppearance(a.shots, idx);
          return <Sequence key={"sprite" + a.first} from={from} durationInFrames={len} layout="none"><SpriteTrack shots={a.shots} holdFrames={len} corner={corner} /></Sequence>;
        })}
        {ov && !subtitlesOnly && SB.shots.flatMap((s) => (s.callouts ?? []).map((c) => ({ c, layout: s.layout }))).map(({ c, layout }, i) => (
          <Sequence key={"c" + i} from={f(c.t0)} durationInFrames={f(c.t1) - f(c.t0)} layout="none"><CalloutDock {...c} layout={layout} /></Sequence>
        ))}
        {ov && <Sequence from={0} durationInFrames={SPEECH_FRAMES} layout="none"><PhraseCaption chunks={CHUNKS} shots={SB.shots} /></Sequence>}
        {showBase && <Audio src={staticFile("audio/voice_edit.wav")} />}
        {/* BGM: pocket stem under the voice (bgm_vocal_pocket.sh); raw stem only in the cold open and the outro swell, crossfaded (retro-bgm-sfx) */}
        {showBase && SB.sfx.map(([t, name, v], i) => <Sequence key={i} from={f(t)} durationInFrames={sfxDurationFrames(name, FPS, SB.sfx_durations, 90)} layout="none"><Audio src={staticFile(`audio/sfx/${name}.wav`)} volume={v} /></Sequence>)}
      </Sequence>
    </AbsoluteFill>
  );
};
