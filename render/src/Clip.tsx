import {getInfo} from '@remotion/google-fonts/Montserrat';
import {useLayoutEffect, useMemo, useRef, useState} from 'react';
import {
  AbsoluteFill, Audio, Freeze, Sequence, OffthreadVideo, cancelRender, continueRender, delayRender, interpolate,
  staticFile, useCurrentFrame, useVideoConfig,
} from 'remotion';
import {Captions, type Band} from './Captions';
import {activeCaption, chunkWords} from './timeline';
import {gamingView} from './Gaming';
import {soundCues} from './sound';
import type {ClipProps, Segment, Word} from './types';

const {fontFamily} = getInfo();
const font = new FontFace(fontFamily, `url("${staticFile('fonts/Montserrat-latin.woff2')}")`, {weight: '900'});
const fontHandle = delayRender('Loading Montserrat');
font.load().then((loaded) => {
  document.fonts.add(loaded);
  continueRender(fontHandle);
}).catch(cancelRender);

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;

const normalize = (text: string) => text.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');

const family = `${fontFamily}, "Kohinoor Devanagari", "Noto Sans Devanagari", sans-serif`;
const grain = `url("data:image/svg+xml,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128"><filter id="n"><feTurbulence type="fractalNoise" baseFrequency=".82" numOctaves="2" stitchTiles="stitch"/></filter><rect width="100%" height="100%" filter="url(#n)"/></svg>')}")`;

type VisualProps = ClipProps & {
  chunks: Word[][];
  transitions: number[];
  keywords: Set<string>;
  showOverlays?: boolean;
};

function hookCenter(preferred: number, half: number, height: number, faces: Band[], maxShift: number) {
  if (!half) return undefined;
  const candidates = [preferred, half, height - half, ...faces.flatMap(([a, b]) => [a - half, b + half])];
  return candidates.filter(y => Math.abs(y - preferred) <= maxShift && y >= half && y <= height - half &&
    faces.every(([a, b]) => y + half <= a || y - half >= b))
    .sort((a, b) => Math.abs(a - preferred) - Math.abs(b - preferred))[0];
}

function Visuals({format = 'vertical', videoSrc, srcWidth, srcHeight, crop = [], segments, hookFrame = 0, hookFaces, words, hook, showOverlays = true,
  replayFrames, cutFrames = [], hypeFrames = [], style = 'bold', chunks, transitions, keywords}: VisualProps) {
  const frame = useCurrentFrame();
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const time = frame / fps;
  const replaying = replayFrames && frame >= replayFrames[0] && frame < replayFrames[1];
  const replayZoom = replaying ? interpolate(frame - replayFrames[0], [0, .22 * fps], [1, 1.12], clamp) : 1;
  const beats = useMemo(() => {
    const events = [0];
    const marked = words.filter(w => w.marked ?? keywords.has(normalize(w.text)));
    for (const next of [...marked.map(w => Math.round(w.start * fps)), durationInFrames]) {
      while (events[events.length - 1] + fps * 4 < next) events.push(events[events.length - 1] + fps * 4);
      if (next < durationInFrames && next > events[events.length - 1]) events.push(next);
    }
    return events;
  }, [words, keywords, fps, durationInFrames]);
  const zoomEvents = useMemo(() => {
    const accents = new Set(words.filter(w => w.marked ?? keywords.has(normalize(w.text)))
      .map(w => Math.round(w.start * fps)));
    const events: {frame: number; kind: 'push' | 'punch' | 'reset'}[] = [];
    const cuts = new Set(cutFrames);
    for (const f of [...new Set([...beats, ...cutFrames])].sort((a, b) => a - b)) {
      const last = events.at(-1)?.kind;
      if ((cuts.has(f) || events.length % 4 === 3) && last !== 'reset' && !accents.has(f)) {
        events.push({frame: f, kind: 'reset'});
        continue;
      }
      const preferred = accents.has(f) ? 'punch' : 'push';
      events.push({frame: f, kind: preferred === last ? 'reset' : preferred});
    }
    return events;
  }, [beats, cutFrames, words, keywords, fps]);
  const event = zoomEvents.filter(e => e.frame <= frame).at(-1)!;
  const age = frame - event.frame;
  const zoom = event.kind === 'reset' ? 1 : event.kind === 'punch'
    ? interpolate(age, [0, 4], [1, 1.15], clamp)
    : interpolate(age, [0, 3 * fps], [1, 1.08], clamp);
  const segment = segments?.find(s => s.start <= time && time < s.end);
  const layout = segment?.layout ?? (segments ? 'wide' : 'single');
  const landscape = format === 'landscape';
  const overlayScale = Math.min(width / 1080, height / 1920);
  const legacyCenter = crop.length > 1
    ? interpolate(time, crop.map(k => k.t), crop.map(k => k.x), clamp) : crop[0]?.x ?? .5;
  function position(key: 'cropX' | 'cropY' | 'topX' | 'topY' | 'bottomX' | 'bottomY' | 'cropHeight' | 'topHeight' | 'bottomHeight', shot?: Segment) {
    const fallback = key.endsWith('Height') ? .23 : .5;
    const points = shot?.positions;
    if (points && points.length > 1) {
      const next = points.findIndex(p => p.t > time);
      if (next < 0) return points[points.length - 1][key] ?? fallback;
      if (next === 0) return points[0][key] ?? fallback;
      const a = points[next - 1], b = points[next];
      const from = a[key] ?? fallback, to = b[key] ?? fallback;
      return shot?.fit === undefined && Math.abs(to - from) > .035 ? from : interpolate(time, [a.t, b.t], [from, to], clamp);
    }
    return points?.[0]?.[key] ?? shot?.[key] ?? (key === 'cropX' ? legacyCenter : fallback);
  }
  const src = staticFile(videoSrc);
  const trimBefore = frame === 0 ? hookFrame : 0;
  const openingFaces = hookFaces?.[frame + (layout === 'single' || layout === 'split' ? trimBefore : 0)] ?? [];
  function projectFaces(w: number, h: number, left: number, top: number, offset: number, panelHeight: number): Band[] {
    return openingFaces.flatMap(([x, y, fw, fh]) => {
      const a = Math.max(0, top + y * h), b = Math.min(panelHeight, top + (y + fh) * h);
      return left + x * w < width && left + (x + fw) * w > 0 && a < b ? [[offset + a, offset + b]] : [];
    });
  }
  function panel(prefix: 'crop' | 'top' | 'bottom', offset: number, panelHeight: number) {
    const scale = Math.max(width / srcWidth, panelHeight / srcHeight) * zoom;
    const w = srcWidth * scale, h = srcHeight * scale;
    const cy = position(`${prefix}Y`, segment);
    const left = Math.min(0, Math.max(width - w, width / 2 - w * position(`${prefix}X`, segment)));
    const top = Math.min(0, Math.max(panelHeight - h, panelHeight / 2 - h * cy));
    let face: Band | undefined;
    if (segment?.[`${prefix}Y`] !== undefined || segment?.positions?.some(p => p[`${prefix}Y`] !== undefined)) {
      const center = top + h * cy;
      const half = h * position(`${prefix}Height`, segment) / 2 + 30;
      face = [offset + Math.max(0, center - half), offset + Math.min(panelHeight, center + half)];
    }
    const view = <div key={prefix} style={{position: 'absolute', top: offset, width, height: panelHeight, overflow: 'hidden'}}>
      <OffthreadVideo src={src} muted trimBefore={trimBefore} style={{
        position: 'absolute', width: w, height: h, maxWidth: 'none', left, top,
      }}/>
    </div>;
    const faces = projectFaces(w, h, left, top, offset, panelHeight);
    if (face) faces.push(face);
    return {view, faces};
  }
  const panels = layout === 'single' ? [panel('crop', 0, height)] : layout === 'split'
    ? [panel('top', 0, height / 2), panel('bottom', height / 2, height / 2)] : [];
  const peakFrame = hypeFrames.filter(f => f <= frame).at(-1)
  const impactAge = peakFrame === undefined ? Infinity : frame - peakFrame
  const game = segment && ['gameplay', 'stack', 'pip'].includes(layout)
    ? gamingView(segment, src, srcWidth, srcHeight, width, height, position('cropX', segment), impactAge, openingFaces) : undefined;
  let faces = game?.faces ?? panels.flatMap(p => p.faces);
  if (layout === 'full' || layout === 'wide') {
    const scale = Math.min(width / srcWidth, height / srcHeight) * (layout === 'full' ? 1 + (zoom - 1) * .25 : 1);
    const w = srcWidth * scale, h = srcHeight * scale;
    faces = projectFaces(w, h, (width - w) / 2, (height - h) / 2, 0, height);
  }
  const active = activeCaption(chunks, time);
  const emojiWord = active?.filter(w => w.emoji && w.start <= time && time < w.start + .75).at(-1);
  const switchIndex = transitions.filter(f => f <= frame).length - 1;
  const switchAge = frame - transitions[switchIndex];
  const strength = switchAge < 4 ? (4 - switchAge) / 4 : 0;
  const blur = switchIndex % 2 === 0 ? strength : 0;
  if (blur && !game && !landscape) {
    const scale = 1 + blur * .055;
    faces = faces.map(([a, b]) => [(a - height / 2) * scale + height / 2, (b - height / 2) * scale + height / 2]);
  }
  const hookEnd = Math.min(2.5, durationInFrames / fps);
  const visible = Boolean(hook && showOverlays && time < hookEnd);
  const card = useRef<HTMLDivElement>(null);
  const [cardHeight, setCardHeight] = useState(0);
  useLayoutEffect(() => {
    if (!visible || !card.current) return;
    const node = card.current;
    const measure = () => setCardHeight(node.offsetHeight);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [visible, hook, layout, width, height]);
  const half = cardHeight ? cardHeight / 2 + 1 : 0;
  const maxShift = game?.divider ? half + 16 * overlayScale : height;
  const hookY = visible ? hookCenter(game?.divider || height * .18, half, height, faces, maxShift) : undefined;
  const captionObstacles: Band[] = hookY === undefined ? faces : [...faces, [hookY - half, hookY + half]];
  const fade = interpolate(time, [Math.max(0, hookEnd - 0.25), hookEnd], [1, 0], clamp);

  return <AbsoluteFill style={{backgroundColor: '#191b21', overflow: 'hidden', fontFamily: family, fontWeight: 900}}>
    {videoSrc && <AbsoluteFill style={{filter: `contrast(1.08) saturate(1.15) sepia(.05) blur(${blur * 6}px)`,
      transform: `scale(${replayZoom * (game || landscape ? 1 : 1 + blur * .055)})`}}>
      {game?.view}
      {layout === 'full' && <OffthreadVideo muted src={src} style={{width, height, objectFit: 'contain',
        transform: `scale(${1 + (zoom - 1) * .25})`}}/>}
      {layout === 'wide' && <>
        <OffthreadVideo muted src={src} style={{width, height, objectFit: 'cover', filter: 'blur(36px)', transform: 'scale(1.12)'}}/>
        <OffthreadVideo muted src={src} style={{position: 'absolute', width, height, objectFit: 'contain'}}/>
      </>}
      {panels.map(p => p.view)}
      {layout === 'split' && <div style={{position: 'absolute', top: height / 2 - 2, width, height: 4, background: 'white'}}/>}
    </AbsoluteFill>}
    <AbsoluteFill style={{background: 'radial-gradient(ellipse at 50% 46%, transparent 44%, rgba(16,9,5,.23) 100%)'}}/>
    {replaying && <AbsoluteFill style={{background: 'radial-gradient(ellipse, transparent 45%, rgba(0,0,0,.24))'}}/>}
    <AbsoluteFill style={{backgroundImage: grain, backgroundPosition: `${frame * 31 % 128}px ${frame * 53 % 128}px`, opacity: .045}}/>
    {switchIndex % 2 === 1 && strength > 0 && <AbsoluteFill style={{background: 'white', opacity: strength * .39}}/>}
    {showOverlays && !replaying && !(game && visible) && <Captions chunk={active} emoji={emojiWord} faces={captionObstacles} style={style} family={family}
      preferredY={game?.divider || height * (landscape ? .76 : .68)} scale={overlayScale * (layout === 'stack' ? .74 : 1)}
      isMarked={w => w.marked ?? keywords.has(normalize(w.text))}/>}
    {visible && <div ref={card} style={{
      position: 'absolute', top: hookY ?? 0, left: '50%', transform: 'translate(-50%, -50%)',
      boxSizing: 'border-box', width: 'max-content', maxWidth: '80%', textAlign: 'center',
      padding: `${(game ? 10 : 18) * overlayScale}px ${24 * overlayScale}px`, borderRadius: 22 * overlayScale,
      backgroundColor: 'white', color: 'black', fontSize: (game ? 48 : 74) * overlayScale, lineHeight: 1.12,
      overflowWrap: 'anywhere', visibility: hookY === undefined ? 'hidden' : 'visible', opacity: fade,
    }}>{hook}</div>}
    <div style={{position: 'absolute', bottom: 0, left: 0, height: 8, background: 'linear-gradient(90deg, #ffce32, #ff825d, #ff68a7)',
      opacity: 0.85, width: `${100 * (frame + 1) / durationInFrames}%`}}/>
  </AbsoluteFill>;
}

export function Clip(props: ClipProps) {
  const {words, segments, musicSrc, emphasis} = props;
  const {fps, durationInFrames} = useVideoConfig();
  const frame = useCurrentFrame();
  const chunks = useMemo(() => chunkWords(words, props.cutFrames ?? [], fps), [words, props.cutFrames, fps]);
  const keywords = useMemo(() => new Set(emphasis.map(normalize)), [emphasis]);
  // Each pipeline segment begins a new layout or tracked subject, even for single-to-single cuts.
  const transitions = useMemo(() => [...new Set((segments ?? []).slice(1)
    .map(s => Math.ceil(s.start * fps - 1e-7)))], [segments, fps]);
  const cues = useMemo(() => soundCues(fps, durationInFrames, props.hook, props.payoffSec, transitions,
    words.filter(w => w.marked ?? keywords.has(normalize(w.text))), chunks, props.hypeFrames, props.replayFrames),
  [fps, durationInFrames, props.hook, props.payoffSec, transitions, words, keywords, chunks, props.hypeFrames, props.replayFrames]);
  const visual = <Visuals {...props} chunks={chunks} keywords={keywords} transitions={transitions}/>;
  const loopStart = Math.max(0, durationInFrames - Math.round(.4 * fps));
  return <AbsoluteFill>
    {visual}
    {durationInFrames > 1 && frame >= loopStart && <AbsoluteFill style={{
      opacity: interpolate(frame, [loopStart, durationInFrames - 1], [0, 1], clamp),
    }}><Freeze frame={0}><Visuals {...props} chunks={chunks} keywords={keywords} transitions={transitions} showOverlays={false}/></Freeze></AbsoluteFill>}
    {props.videoSrc && <Audio src={staticFile(props.videoSrc)}/>}
    {cues.map(cue => <Sequence key={cue.frame} from={cue.frame} durationInFrames={fps}>
      <Audio src={staticFile(`sfx/${cue.name}.wav`)} volume={cue.volume}/>
    </Sequence>)}
    {musicSrc && <Audio src={staticFile(musicSrc)} loop volume={() => {
      const time = frame / fps;
      const distance = words.reduce((gap, w) => Math.min(gap, Math.max(w.start - time, time - w.end, 0)), 1);
      return interpolate(distance, [0, .3], [.12, .21], clamp);
    }}/>}
  </AbsoluteFill>;
}
