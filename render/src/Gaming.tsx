import {OffthreadVideo} from 'remotion';
import type {Band} from './Captions';
import type {Box, Segment} from './types';

const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));

export function gamingView(shot: Segment, src: string, sw: number, sh: number,
  width: number, height: number, focus: number, impactAge: number, openingFaces: Box[]) {
  const faces: Band[] = [];
  const layers: React.ReactNode[] = [];
  const cam = shot.facecam;
  const face = shot.face ?? cam;

  // Convert a source rectangle into a clipped panel and project its visible face into output pixels.
  function draw(key: string, viewport: Box, region: Box, cx: number, cy: number, rounded = false) {
    const [left, top, w, h] = viewport;
    const [rx, ry, rw, rh] = region;
    const impact = key === 'game' ? Math.max(0, 1 - impactAge / 12) : 0;
    const shake = impact ? Math.cos(impactAge * 2.3) * impact * w * .007 : 0;
    const scale = (1 + .11 * impact) * Math.max(w / (rw * sw), h / (rh * sh));
    const vw = sw * scale, vh = sh * scale;
    const x = clamp(w / 2 - cx * vw + shake, w - (rx + rw) * vw, -rx * vw);
    const y = clamp(h / 2 - cy * vh - shake / 2, h - (ry + rh) * vh, -ry * vh);
    for (const [fx, fy, fw, fh] of face ? [face, ...openingFaces] : openingFaces) {
      const a = Math.max(0, y + fy * vh), b = Math.min(h, y + (fy + fh) * vh);
      if (a < b && x + fx * vw < w && x + (fx + fw) * vw > 0) faces.push([top + a - 8, top + b + 8]);
    }
    layers.push(<div key={key} style={{position: 'absolute', left, top, width: w, height: h,
      overflow: 'hidden', borderRadius: rounded ? 18 : 0, boxShadow: rounded ? '0 2px 12px #000a' : undefined}}>
      <OffthreadVideo muted src={src} style={{position: 'absolute', left: x, top: y, width: vw, height: vh, maxWidth: 'none'}}/>
    </div>);
  }

  const stack = shot.layout === 'stack' && Boolean(cam);
  const divider = stack ? Math.round(height * .35) : 0;
  const gameHeight = height - divider;
  const contain = !stack && (width > height || (shot.layout === 'gameplay' && shot.fit !== 'crop'));
  const fit = Math.min(width / sw, gameHeight / sh);
  const game: Box = contain
    ? [(width - sw * fit) / 2, (height - sh * fit) / 2, sw * fit, sh * fit]
    : [0, divider, width, gameHeight];
  if (contain && (game[0] > 1 || game[1] > 1)) {
    layers.push(<OffthreadVideo key="back" muted src={src} style={{position: 'absolute', width, height,
      objectFit: 'cover', filter: 'blur(36px)', transform: 'scale(1.12)'}}/>);
  }
  let action = focus;
  if (cam && !contain) {
    // Keep the burned-in webcam out of the action panel whenever the remaining source is wide enough.
    const half = Math.min(1, game[2] / game[3] * sh / sw) / 2;
    if (cam[0] + cam[2] < 1 - 2 * half && cam[0] + cam[2] / 2 < .5) action = Math.max(action, cam[0] + cam[2] + half);
    if (cam[0] > 2 * half && cam[0] + cam[2] / 2 >= .5) action = Math.min(action, cam[0] - half);
  }
  draw('game', game, [0, 0, 1, 1], action, .5);

  if (cam && face) {
    const [x, y, w, h] = cam;
    const cx = face[0] + face[2] / 2, cy = face[1] + face[3] / 2;
    if (stack) {
      draw('cam', [0, 0, width, divider], cam, cx, cy);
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
