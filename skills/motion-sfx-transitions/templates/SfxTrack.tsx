// Places each SFX on its exact frame from a cue list (cues.json written by opener_cues.py or by hand from the storyboard).
// One <Sequence> per cue, so Remotion mixes the sound sample-accurately at frame/fps. Volume per role is a gain in dB relative to
// the file (set from the house role offsets at the mix stage); the final loudness is set once by the master (loudness-mastering).
import React from "react";
import { Audio, Sequence, staticFile } from "remotion";

export interface Cue { frame: number; sound: string; role: "whoosh" | "impact" | "ui"; event?: string; event_frame?: number; gain_db?: number }
const dbToGain = (db: number): number => Math.pow(10, db / 20);

export const SfxTrack: React.FC<{ cues: Cue[]; roleGainDb?: Partial<Record<Cue["role"], number>> }> = ({ cues, roleGainDb = {} }) => (
  <>
    {cues.map((c, i) => (
      <Sequence key={i} from={c.frame} layout="none" name={`sfx ${c.role} ${c.event ?? ""}`}>
        <Audio src={staticFile(c.sound)} volume={dbToGain((c.gain_db ?? 0) + (roleGainDb[c.role] ?? 0))} />
      </Sequence>
    ))}
  </>
);
