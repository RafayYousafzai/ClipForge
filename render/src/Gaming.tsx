import {useCallback, useRef} from 'react';
import {OffthreadVideo} from 'remotion';
import {gameplayLeft} from './timeline';
import type {Band} from './Captions';
import type {Box, Segment} from './types';

const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));

type Panel = {source: Box; viewport: Box};

// The stacked view shows the same frame twice. Fetch and decode it once per output frame.
function StackVideo({panels, src, width, height}: {panels: Panel[]; src: string; width: number; height: number}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const paint = useCallback((frame: CanvasImageSource) => {
    const context = canvas.current?.getContext('2d');
    if (!context || (frame instanceof HTMLVideoElement && frame.readyState < 2)) return;
    for (const panel of panels) context.drawImage(frame, ...panel.source, ...panel.viewport);
  }, [panels]);
  return <>
    <canvas ref={canvas} width={width} height={height}/>
    <OffthreadVideo src={src} muted onVideoFrame={paint} style={{position: 'absolute', opacity: 0, width: 1, height: 1}}/>
  </>;
}

// Single-decode blurred backdrop + crisp foreground for letterboxed gameplay views.
function ContainBackdropVideo({src, sw, sh, width, height, viewport, left, top, vw, vh}: {
  src: string; sw: number; sh: number; width: number; height: number;
  viewport: Box; left: number; top: number; vw: number; vh: number;
}) {
  const bg = useRef<HTMLCanvasElement>(null);
  const bw = Math.max(64, Math.round(width / 6));
  const bh = Math.max(64, Math.round(height / 6));
  const paint = useCallback((frame: CanvasImageSource) => {
    const ctx = bg.current?.getContext('2d');
    if (!ctx || (frame instanceof HTMLVideoElement && frame.readyState < 2)) return;
    const cover = Math.max(bw / sw, bh / sh);
    const dw = sw * cover, dh = sh * cover;
    ctx.drawImage(frame, (bw - dw) / 2, (bh - dh) / 2, dw, dh);
  }, [bw, bh, sw, sh]);
  return <>
    <canvas ref={bg} width={bw} height={bh} style={{
      position: 'absolute', width, height, filter: 'blur(9px)', transform: 'scale(1.12)',
    }}/>
    <div style={{position: 'absolute', left: viewport[0], top: viewport[1], width: viewport[2], height: viewport[3], overflow: 'hidden'}}>
      <OffthreadVideo muted src={src} onVideoFrame={paint}
        style={{position: 'absolute', left, top, width: vw, height: vh, maxWidth: 'none'}}/>
    </div>
  </>;
}

export function gamingView(shot: Segment, src: string, sw: number, sh: number,
  width: number, height: number, focus: number, impactAge: number, openingFaces: Box[], power = 1) {
  const faces: Band[] = [];
  const layers: React.ReactNode[] = [];
  const cam = shot.facecam;
  const face = shot.face ?? cam;

  const stack = shot.layout === 'stack' && Boolean(cam);
  const stackPanels: Panel[] = [];

  // Convert a source rectangle into a clipped panel and project its visible face into output pixels.
  function draw(key: string, viewport: Box, region: Box, cx: number, cy: number, rounded = false, withBackdrop = false) {
    const [left, top, w, h] = viewport;
    const [rx, ry, rw, rh] = region;
    const impact = key === 'game' ? Math.max(0, 1 - impactAge / 12) * power : 0;
    const shake = impact ? Math.cos(impactAge * 2.3) * impact * w * .007 : 0;
    const scale = (1 + .11 * impact) * Math.max(w / (rw * sw), h / (rh * sh));
    const vw = sw * scale, vh = sh * scale;
    const x = key === 'game' ? gameplayLeft(w, vw, cx) : clamp(w / 2 - cx * vw, w - (rx + rw) * vw, -rx * vw);
    const y = clamp(h / 2 - cy * vh - shake / 2, h - (ry + rh) * vh, -ry * vh);
    for (const [fx, fy, fw, fh] of face ? [face, ...openingFaces] : openingFaces) {
      const a = Math.max(0, y + fy * vh), b = Math.min(h, y + (fy + fh) * vh);
      if (a < b && x + fx * vw < w && x + (fx + fw) * vw > 0) faces.push([top + a - 8, top + b + 8]);
    }
    if (stack) {
      stackPanels.push({source: [-x / scale, -y / scale, w / scale, h / scale], viewport});
      return;
    }
    if (withBackdrop) {
      layers.push(<ContainBackdropVideo key={key} src={src} sw={sw} sh={sh} width={width} height={height}
        viewport={viewport} left={x} top={y} vw={vw} vh={vh}/>);
      return;
    }
    layers.push(<div key={key} style={{position: 'absolute', left, top, width: w, height: h,
      overflow: 'hidden', borderRadius: rounded ? 18 : 0, boxShadow: rounded ? '0 2px 12px #000a' : undefined}}>
      <OffthreadVideo muted src={src} style={{position: 'absolute', left: x, top: y, width: vw, height: vh, maxWidth: 'none'}}/>
    </div>);
  }

  const divider = stack ? Math.round(height * .35) : 0;
  const gameHeight = height - divider;
  const contain = !stack && (width > height || (shot.layout === 'gameplay' && shot.fit !== 'crop'));
  const fit = Math.min(width / sw, gameHeight / sh);
  const game: Box = contain
    ? [(width - sw * fit) / 2, (height - sh * fit) / 2, sw * fit, sh * fit]
    : [0, divider, width, gameHeight];
  const needsBackdrop = contain && (game[0] > 1 || game[1] > 1);
  draw('game', game, [0, 0, 1, 1], focus, .5, false, needsBackdrop);

  if (cam && face) {
    const [x, y, w, h] = cam;
    const cx = face[0] + face[2] / 2, cy = face[1] + face[3] / 2;
    if (stack) {
      draw('cam', [0, 0, width, divider], cam, cx, cy);
      layers.push(<StackVideo key="stack" src={src} panels={stackPanels} width={width} height={height}/>);
      layers.push(<div key="divider" style={{position: 'absolute', top: divider - 2, width, height: 4, background: '#ffce32'}}/>);
    } else if (contain) {
      // Cover the embedded landscape camera in place so there is just one visible streamer.
      const pw = game[2] * Math.min(1, w * 1.12), ph = game[3] * Math.min(1, h * 1.12);
      const px = clamp((x + w / 2) * game[2] - pw / 2, 0, game[2] - pw);
      const py = clamp((y + h / 2) * game[3] - ph / 2, 0, game[3] - ph);
      draw('cam', [game[0] + px, game[1] + py, pw, ph], cam, cx, cy, true);
    } else {
      const pw = width * .28, ph = Math.min(height * .3, pw * h * sh / (w * sw));
      draw('cam', [cx < .5 ? 16 : width - pw - 16, cy < .5 ? 16 : height - ph - 16, pw, ph], cam, cx, cy, true);
    }
  }
  return {view: layers, faces, divider};
}
