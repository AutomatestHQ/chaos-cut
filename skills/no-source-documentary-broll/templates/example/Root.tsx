// Example: 1080x1920, 30 fps, 150 frames. Generated placeholder cards (own work, no licence needed): swap `src` for licensed photos from fetch_commons.py.
import React from "react";
import { Composition } from "remotion";
import { CameraBoard, BoardProps } from "./CameraBoard";

const props: BoardProps = {
  items: [
    { id: "a", x: 0, y: 0, w: 720, h: 900, rot: -2, label: "1903", tint: "#3b2f63" },
    { id: "b", x: 1100, y: -260, w: 760, h: 560, rot: 3, label: "KITTY HAWK", tint: "#2f4f63" },
    { id: "c", x: 700, y: 760, w: 640, h: 800, rot: -4, label: "12 SEC", tint: "#63402f" },
    { id: "d", x: -820, y: 520, w: 600, h: 740, rot: 2, label: "WRIGHT", tint: "#2f6350" },
  ],
  camera: [
    { frame: 0, x: 0, y: 0, zoom: 1.0 }, { frame: 45, x: 1100, y: -260, zoom: 1.15 }, { frame: 95, x: 700, y: 760, zoom: 1.1 }, { frame: 149, x: 150, y: 300, zoom: 0.42 },
  ],
  heroes: [{ from: 0, to: 40, id: "a" }, { from: 40, to: 90, id: "b" }, { from: 90, to: 130, id: "c" }],
  hits: [
    { frame: 18, kind: "stamp", text: "1903", fx: 0.5, fy: 0.25 },
    { frame: 60, kind: "number", to: 120, fx: 0.5, fy: 0.5 },
    { frame: 104, kind: "stamp", text: "عاجل", fx: 0.5, fy: 0.75, color: "#FF5964" },
  ],
};

export const Root: React.FC = () => (
  <Composition id="CameraBoardExample" component={CameraBoard} defaultProps={props} width={1080} height={1920} fps={30} durationInFrames={150} />
);
