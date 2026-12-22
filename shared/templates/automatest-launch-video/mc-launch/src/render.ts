import reveal from './reveal?project';
import host from './host?project';
import stagetest from './stagetest?project';
import {Renderer, Vector2} from '@motion-canvas/core';
const params = new URLSearchParams(location.search);
const proj = params.get('project') ?? 'reveal';
const pass = params.get('pass') ?? 'back';
const name = params.get('name') ?? (proj + '-' + pass);
(window as any).__PASS = pass;
const from = Number(params.get('from') ?? 0);
const to = Number(params.get('to') ?? 1e9);
const P = proj === 'host' ? host : proj === 'stagetest' ? stagetest : reveal;
P.logger.onLogged.subscribe((p: any) => { if (p.level === 'error' || p.level === 'warn') console.error('[mc]', p.level, p.message, p.stack ?? '', p.object ? JSON.stringify(p.object).slice(0, 300) : ''); });
const r = new Renderer(P);
r.onFinished.subscribe(res => { (window as any).__done = String(res); });
r.render({ name, range: [from, to], fps: 60, size: new Vector2(1920, 1080), resolutionScale: 1, colorSpace: 'srgb', background: null,
  exporter: { name: '@motion-canvas/core/image-sequence', options: { fileType: 'image/png', quality: 100, groupByScene: false } } });
