import React from "react";
import { Composition } from "remotion";
import { Short, TOTAL_FRAMES } from "./Short";
import { FPS, H, W } from "./theme";
export const RemotionRoot: React.FC = () => (
  <Composition id="Short" component={Short} durationInFrames={TOTAL_FRAMES} fps={FPS} width={W} height={H} defaultProps={{ guide: false, overlays: true }} />
);
