// CameraRig: applies a camera plan (skills/camera-moves) to ONE plate layer in Remotion. Rigid only: translate + uniform scale about a
// fixed origin. Nothing here rotates, skews, adds perspective, blurs or warps the picture (owner rule 2026-12-12).
//
//   <AbsoluteFill>
//     <CameraRig plan={plan}><OffthreadVideo muted src={staticFile("plate.mp4")} /></CameraRig>   // the plate moves
//     <Captions /> <Logo /> <Chips />                                                            // overlays stay OUTSIDE the rig: safe zones never move
//   </AbsoluteFill>
//
// Author the plan as JSON (templates/camera-plan.example.json) and run `camera_moves.py check` on it BEFORE rendering: it enforces the zoom
// gate, the effective-upscale cap, the eye-line and headroom bands and the angle-cut rules from shared/house-standards.json.
import React from "react";
import { AbsoluteFill, useCurrentFrame } from "remotion";
import { CameraPlan, CameraState, cssFor, evaluate } from "./camera_math";

export const useCamera = (plan: CameraPlan, frameOffset = 0): CameraState => evaluate(plan, Math.max(0, useCurrentFrame() + frameOffset));

export const CameraRig: React.FC<{ plan: CameraPlan; frameOffset?: number; children: React.ReactNode }> = ({ plan, frameOffset = 0, children }) => {
  const s = useCamera(plan, frameOffset);
  const { transform, transformOrigin } = cssFor(s, plan.frame.w, plan.frame.h);
  // willChange keeps the layer on the GPU compositor; no filter, no backface or 3D property, so the picture is never resampled by anything but the scale
  // plate.mirror flips the plate horizontally BEFORE the camera moves (a cheap angle change; only for plates with no text, logo or HUD)
  const inner = plan.plate?.mirror ? <AbsoluteFill style={{ transform: "scaleX(-1)" }}>{children}</AbsoluteFill> : children;
  return <AbsoluteFill style={{ transform, transformOrigin, willChange: "transform" }}>{inner}</AbsoluteFill>;
};

// Small builders so a composition can write a move inline; they only produce plan JSON, the maths stays in camera_math.ts.
export const plan = (p: Pick<CameraPlan, "fps" | "duration_frames" | "frame" | "moves" | "start">): CameraPlan => ({ schema: "camera-plan/1", ...p });
export const punchIn = (t0: number, amount?: number, hold_frames?: number) => ({ type: "punch_in" as const, t0, amount, hold_frames });
export const pushIn = (t0: number, t1: number, to: number) => ({ type: "push_in" as const, t0, t1, to });
export const pullOut = (t0: number, t1: number, to: number) => ({ type: "pull_out" as const, t0, t1, to });
export const angleCut = (t: number, scale: number, origin?: { x: number; y: number }, label?: string) => ({ type: "angle_cut" as const, t, scale, origin, label });
