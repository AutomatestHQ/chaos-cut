// Demo: the Handjet title opener with timed SFX (1080x1920, 30 fps, 100 frames). Lines and cues are data: public/data/opener_lines.json
// and public/data/sfx_cues.json (written by opener_cues.py from the same timing the opener uses).
import React from "react";
import { AbsoluteFill, Composition } from "remotion";
import { HandjetTitleOpener } from "./HandjetTitleOpener";
import { Cue, SfxTrack } from "./SfxTrack";
import lines from "../public/data/opener_lines.json";
import cues from "../public/data/sfx_cues.json";

const Demo: React.FC = () => (
  <AbsoluteFill style={{ background: "#0B0B1A" }}>
    <HandjetTitleOpener lines={lines as any} durationInFrames={100} fontSize={120} letterReveal />
    <SfxTrack cues={cues as Cue[]} roleGainDb={{ whoosh: -6, impact: -3, ui: -9 }} />
  </AbsoluteFill>
);

export const Root: React.FC = () => (
  <Composition id="OpenerWithSfxExample" component={Demo} width={1080} height={1920} fps={30} durationInFrames={100} />
);
