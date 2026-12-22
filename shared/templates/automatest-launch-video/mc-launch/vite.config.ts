import {defineConfig} from 'vite';
import mc from '@motion-canvas/vite-plugin';
const motionCanvas: any = (mc as any).default ?? mc;
export default defineConfig({ plugins: [motionCanvas({ project: ['./src/reveal.ts', './src/host.ts', './src/stagetest.ts'], output: './output' })], server: { port: 9124, strictPort: true } });
