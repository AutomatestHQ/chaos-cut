// SPDX-License-Identifier: Apache-2.0
// Clean-room singleton WebGL context pooler for ChaosCut motion compositing.
// Enforces a strict active-context ceiling (<= 2, default 1), handles graceful
// acquire/release reuse and context-loss recovery, and avoids unmount leaks.

import React, { useEffect, useRef, useState } from "react";

export const DEFAULT_MAX_GL_CONTEXTS = 1;
export const HARD_MAX_GL_CONTEXTS = 2;

export interface GLContextSlot<T = unknown> {
  id: number;
  key: string;
  resource: T | null;
  refCount: number;
  lost: boolean;
  restoreCount: number;
  lastUsedSeq: number;
}

export interface GLAcquireResult<T = unknown> {
  slot: GLContextSlot<T>;
  reused: boolean;
  evictedKey: string | null;
}

export interface GLPoolStats {
  maxActive: number;
  activeCount: number;
  idleCount: number;
  liveSlotCount: number;
  peakActive: number;
  totalCreated: number;
  totalReused: number;
  totalEvicted: number;
  totalLost: number;
  totalRestored: number;
  leakedCount: number;
}

export interface GLPoolOptions<T = unknown> {
  maxActive?: number;
  onCreate?: (key: string) => T;
  onDispose?: (resource: T | null, key: string) => void;
}

function validateMaxActive(maxActive: number): number {
  if (!Number.isInteger(maxActive) || maxActive < 1 || maxActive > HARD_MAX_GL_CONTEXTS) {
    throw new RangeError(
      `maxActive must be an integer between 1 and ${HARD_MAX_GL_CONTEXTS}, got ${maxActive}`
    );
  }
  return maxActive;
}

export class GLViewPool<T = unknown> {
  readonly maxActive: number;
  private readonly onCreate?: (key: string) => T;
  private readonly onDispose?: (resource: T | null, key: string) => void;
  private readonly active = new Map<string, GLContextSlot<T>>();
  private readonly idle = new Map<string, GLContextSlot<T>>();
  private nextId = 1;
  private seq = 1;
  private peakActive = 0;
  private totalCreated = 0;
  private totalReused = 0;
  private totalEvicted = 0;
  private totalLost = 0;
  private totalRestored = 0;

  constructor(options: GLPoolOptions<T> = {}) {
    this.maxActive = validateMaxActive(options.maxActive ?? DEFAULT_MAX_GL_CONTEXTS);
    this.onCreate = options.onCreate;
    this.onDispose = options.onDispose;
  }

  acquire(key: string): GLAcquireResult<T> {
    if (!key) {
      throw new RangeError("GLViewPool key must be a non-empty string");
    }
    const existing = this.active.get(key);
    if (existing) {
      existing.refCount += 1;
      existing.lastUsedSeq = this.seq++;
      this.totalReused += 1;
      return { slot: existing, reused: true, evictedKey: null };
    }

    const parked = this.idle.get(key);
    if (parked) {
      this.idle.delete(key);
      parked.refCount = 1;
      parked.lastUsedSeq = this.seq++;
      this.active.set(key, parked);
      this.totalReused += 1;
      this.peakActive = Math.max(this.peakActive, this.active.size);
      return { slot: parked, reused: true, evictedKey: null };
    }

    if (this.active.size >= this.maxActive) {
      throw new Error(
        `GLViewPool cap reached (${this.active.size}/${this.maxActive} active); release a context before acquiring '${key}'`
      );
    }

    let evictedKey: string | null = null;
    if (this.active.size + this.idle.size >= this.maxActive && this.idle.size > 0) {
      const oldest = this.pickOldestIdle();
      if (oldest) {
        this.idle.delete(oldest.key);
        evictedKey = oldest.key;
        this.totalEvicted += 1;
        this.totalReused += 1;
        if (this.onDispose) {
          this.onDispose(oldest.resource, oldest.key);
        }
        oldest.key = key;
        oldest.resource = this.onCreate ? this.onCreate(key) : null;
        oldest.refCount = 1;
        oldest.lost = false;
        oldest.restoreCount = 0;
        oldest.lastUsedSeq = this.seq++;
        this.active.set(key, oldest);
        this.peakActive = Math.max(this.peakActive, this.active.size);
        return { slot: oldest, reused: true, evictedKey };
      }
    }

    const slot: GLContextSlot<T> = {
      id: this.nextId++,
      key,
      resource: this.onCreate ? this.onCreate(key) : null,
      refCount: 1,
      lost: false,
      restoreCount: 0,
      lastUsedSeq: this.seq++,
    };
    this.active.set(key, slot);
    this.totalCreated += 1;
    this.peakActive = Math.max(this.peakActive, this.active.size);
    return { slot, reused: false, evictedKey: null };
  }

  tryAcquire(key: string): GLAcquireResult<T> | null {
    if (!this.active.has(key) && !this.idle.has(key) && this.active.size >= this.maxActive) {
      return null;
    }
    return this.acquire(key);
  }

  release(key: string): boolean {
    const slot = this.active.get(key);
    if (!slot) {
      return false;
    }
    slot.refCount -= 1;
    slot.lastUsedSeq = this.seq++;
    if (slot.refCount > 0) {
      return true;
    }
    this.active.delete(key);
    if (slot.lost) {
      this.disposeSlot(slot);
      return true;
    }
    this.idle.set(key, slot);
    return true;
  }

  markLost(key: string): boolean {
    const activeSlot = this.active.get(key);
    if (activeSlot) {
      if (!activeSlot.lost) {
        activeSlot.lost = true;
        this.totalLost += 1;
      }
      return true;
    }
    const idleSlot = this.idle.get(key);
    if (idleSlot) {
      this.idle.delete(key);
      if (!idleSlot.lost) {
        this.totalLost += 1;
      }
      this.disposeSlot(idleSlot);
      return true;
    }
    return false;
  }

  markRestored(key: string): boolean {
    const slot = this.active.get(key) ?? this.idle.get(key);
    if (!slot || !slot.lost) {
      return false;
    }
    slot.lost = false;
    slot.restoreCount += 1;
    this.totalRestored += 1;
    return true;
  }

  disposeAll(): void {
    for (const slot of this.active.values()) {
      this.disposeSlot(slot);
    }
    for (const slot of this.idle.values()) {
      this.disposeSlot(slot);
    }
    this.active.clear();
    this.idle.clear();
  }

  stats(): GLPoolStats {
    return {
      maxActive: this.maxActive,
      activeCount: this.active.size,
      idleCount: this.idle.size,
      liveSlotCount: this.active.size + this.idle.size,
      peakActive: this.peakActive,
      totalCreated: this.totalCreated,
      totalReused: this.totalReused,
      totalEvicted: this.totalEvicted,
      totalLost: this.totalLost,
      totalRestored: this.totalRestored,
      leakedCount: this.active.size,
    };
  }

  private pickOldestIdle(): GLContextSlot<T> | null {
    let oldest: GLContextSlot<T> | null = null;
    for (const slot of this.idle.values()) {
      if (!oldest || slot.lastUsedSeq < oldest.lastUsedSeq) {
        oldest = slot;
      }
    }
    return oldest;
  }

  private disposeSlot(slot: GLContextSlot<T>): void {
    if (this.onDispose) {
      this.onDispose(slot.resource, slot.key);
    }
    slot.resource = null;
    slot.refCount = 0;
  }
}

let singletonPool: GLViewPool<unknown> | null = null;

export function getGLViewPool(maxActive: number = DEFAULT_MAX_GL_CONTEXTS): GLViewPool<unknown> {
  const validated = validateMaxActive(maxActive);
  if (singletonPool === null) {
    singletonPool = new GLViewPool({ maxActive: validated });
    return singletonPool;
  }
  if (singletonPool.maxActive !== validated) {
    throw new RangeError(
      `Singleton GLViewPool already initialized with maxActive=${singletonPool.maxActive}, requested ${validated}`
    );
  }
  return singletonPool;
}

export function resetGLViewPool(): void {
  if (singletonPool !== null) {
    singletonPool.disposeAll();
    singletonPool = null;
  }
}

export interface GLViewPoolCanvasProps {
  slotKey: string;
  width: number;
  height: number;
  maxActive?: number;
  contextAttributes?: WebGLContextAttributes;
  onContextReady?: (gl: WebGL2RenderingContext | WebGLRenderingContext, slotId: number) => void;
  onContextLost?: (slotKey: string) => void;
  onContextRestored?: (slotKey: string) => void;
  fallback?: React.ReactNode;
  style?: React.CSSProperties;
}

export type GLSlotStatus = "idle" | "ready" | "lost" | "pool-full" | "unavailable";

export const GLViewPoolCanvas: React.FC<GLViewPoolCanvasProps> = ({
  slotKey,
  width,
  height,
  maxActive = DEFAULT_MAX_GL_CONTEXTS,
  contextAttributes,
  onContextReady,
  onContextLost,
  onContextRestored,
  fallback = null,
  style,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [status, setStatus] = useState<GLSlotStatus>("idle");
  const callbacksRef = useRef({ onContextReady, onContextLost, onContextRestored, contextAttributes });
  callbacksRef.current = { onContextReady, onContextLost, onContextRestored, contextAttributes };

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) {
      return undefined;
    }
    const pool = getGLViewPool(maxActive);
    const acquired = pool.tryAcquire(slotKey);
    if (!acquired) {
      setStatus("pool-full");
      return undefined;
    }

    const handleLost = (event: Event) => {
      event.preventDefault();
      pool.markLost(slotKey);
      setStatus("lost");
      callbacksRef.current.onContextLost?.(slotKey);
    };

    const handleRestored = () => {
      const attrs = callbacksRef.current.contextAttributes;
      const restored = canvas.getContext("webgl2", attrs) ?? canvas.getContext("webgl", attrs);
      if (!restored) {
        setStatus("unavailable");
        return;
      }
      pool.markRestored(slotKey);
      setStatus("ready");
      callbacksRef.current.onContextReady?.(restored, acquired.slot.id);
      callbacksRef.current.onContextRestored?.(slotKey);
    };

    canvas.addEventListener("webglcontextlost", handleLost);
    canvas.addEventListener("webglcontextrestored", handleRestored);

    const attrs = callbacksRef.current.contextAttributes;
    const gl = canvas.getContext("webgl2", attrs) ?? canvas.getContext("webgl", attrs);
    if (!gl) {
      setStatus("unavailable");
    } else {
      setStatus("ready");
      callbacksRef.current.onContextReady?.(gl, acquired.slot.id);
    }

    return () => {
      canvas.removeEventListener("webglcontextlost", handleLost);
      canvas.removeEventListener("webglcontextrestored", handleRestored);
      pool.release(slotKey);
    };
  }, [slotKey, maxActive]);

  if (status === "pool-full" || status === "unavailable") {
    return (
      <div data-gl-status={status} style={{ width, height, ...style }}>
        {fallback}
      </div>
    );
  }

  return (
    <div data-gl-status={status} style={{ width, height, position: "relative", ...style }}>
      <canvas
        ref={canvasRef}
        width={width}
        height={height}
        data-gl-status={status}
        style={{ width, height, display: status === "lost" ? "none" : "block" }}
      />
      {status === "lost" ? fallback : null}
    </div>
  );
};
