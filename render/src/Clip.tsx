import {getInfo} from '@remotion/google-fonts/Montserrat';
import {useCallback, useMemo, useRef, useState} from 'react';
import {
  AbsoluteFill, Audio, Img, Freeze, Sequence, OffthreadVideo, cancelRender, continueRender, delayRender, interpolate,
  staticFile, useCurrentFrame, useVideoConfig,
} from 'remotion';
import {Captions, type Band} from './Captions';
import {HookCard, resolveHookStyle} from './HookCard';
import {activeCaption, chunkWords} from './timeline';
import {gamingView} from './Gaming';
import {intensity, jumpCutZoom, musicGain, scheduleEffects, type Effect} from './effects';
import {safeBounds} from './safeZone';
import {soundCues} from './sound';
import type {Box, ClipProps, Segment, Word} from './types';

function WideVideo({src, sw, sh, width, height}: {
  src: string; sw: number; sh: number; width: number; height: number;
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
      position: 'absolute', width, height,
      filter: 'blur(8px) brightness(0.42)', transform: 'scale(1.15)',
    }}/>
    <OffthreadVideo muted src={src} onVideoFrame={paint} style={{position: 'absolute', width, height, objectFit: 'contain'}}/>
  </>;
}

type SplitPanel = {source: Box; viewport: Box; radius: number};

function SplitVideo({src, trimBefore, panels, width, height}: {
  src: string; trimBefore: number; panels: SplitPanel[]; width: number; height: number;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const paint = useCallback((frame: CanvasImageSource) => {
    const ctx = canvas.current?.getContext('2d');
    if (!ctx || (frame instanceof HTMLVideoElement && frame.readyState < 2)) return;
    ctx.clearRect(0, 0, width, height);
    for (const p of panels) {
      ctx.save();
      if (p.radius > 0 && typeof ctx.roundRect === 'function') {
        ctx.beginPath();
        ctx.roundRect(p.viewport[0], p.viewport[1], p.viewport[2], p.viewport[3], p.radius);
        ctx.clip();
      }
      ctx.drawImage(frame, ...p.source, ...p.viewport);
      ctx.restore();
    }
  }, [panels, width, height]);
  return <>
    <canvas ref={canvas} width={width} height={height} style={{position: 'absolute', width, height}}/>
    <OffthreadVideo muted src={src} trimBefore={trimBefore} onVideoFrame={paint}
      style={{position: 'absolute', opacity: 0, width: 1, height: 1}}/>
  </>;
}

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

type VisualProps = ClipProps & {
  chunks: Word[][];
  events: Effect[];
  keywords: Set<string>;
  showOverlays?: boolean;
};

function Visuals({
  format = 'vertical', videoSrc, srcWidth, srcHeight, crop = [], segments, hookFrame = 0, hookFaces, hook,
  hookStyle = 'auto', hookHighlight, showOverlays = true, replayFrames, cutFrames = [], onsetFrames,
  effects = 'balanced', brand, style = 'bold', safeZone, burnedCaptionBand, chunks, events, keywords,
}: VisualProps) {
  const frame = useCurrentFrame();
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const time = frame / fps;
  const replaying = replayFrames && frame >= replayFrames[0] && frame < replayFrames[1];
  const power = intensity[effects];
  const event = showOverlays ? events.filter(e => e.frame <= frame).at(-1) : undefined;
  const age = event ? (frame - event.frame) / fps : 0;
  const kind = event?.kind;
  const attack = Math.min(1, age / (kind === 'reaction' ? .17 : .09));
  const rise = kind === 'reaction' ? Math.sin(attack * Math.PI / 2) : 1 - (1 - attack) ** 3;
  const punch = (kind === 'punch' || kind === 'reaction') ? rise * Math.max(0, 1 - Math.max(0, age - .2) / .5) : 0;
  const segment = segments?.find(s => s.start <= time && time < s.end);
  const layout = segment?.layout ?? (segments ? 'wide' : 'single');
  const gaming = ['gameplay', 'stack', 'pip'].includes(layout);
  const shake = !gaming && kind === 'shake' ? Math.max(0, 1 - age / .35) * power : 0;
  const transition = Math.max(0, 1 - age / .16) * power;
  const whip = kind === 'whip' ? transition : 0;
  const onset = onsetFrames?.filter(f => f <= frame).at(-1);
  const pulse = showOverlays && onset !== undefined ? Math.max(0, 1 - (frame - onset) / (.14 * fps)) : 0;
  const replayZoom = replaying ? interpolate(frame - replayFrames[0], [0, .22 * fps], [1, 1 + .12 * power], clamp) : 1;
  const cutZoom = jumpCutZoom(frame, cutFrames, fps, power, !gaming && layout === 'single' && !replaying);
  const zoom = replayZoom * cutZoom + punch * .10 * power + shake * .045 + whip * .055 + pulse * .011 * power;
  const shift = (whip * .022 + shake * .009 * Math.cos(age * 115)) * width;
  const captionFamily = brand ? `"${brand.font}", ${family}` : family;
  const landscape = format === 'landscape';
  const overlayScale = Math.min(width / 1080, height / 1920);
  const safe = safeBounds(format, width, height, safeZone);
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
      if (b.cut) return from;
      return interpolate(time, [a.t, b.t], [from, to], clamp);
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

  function panel(prefix: 'crop' | 'top' | 'bottom', offset: number, panelHeight: number, rounded = false) {
    const scale = Math.max(width / srcWidth, panelHeight / srcHeight);
    const w = srcWidth * scale, h = srcHeight * scale;
    const cy = position(`${prefix}Y`, segment);
    const left = Math.min(0, Math.max(width - w, width / 2 - w * position(`${prefix}X`, segment)));
    // Rule-of-thirds upper headroom on vertical single shots keeps faces cinematic and clear of captions.
    const anchorRatio = layout === 'single' && !landscape ? 0.36 : 0.45;
    const top = Math.min(0, Math.max(panelHeight - h, panelHeight * anchorRatio - h * cy));
    let face: Band | undefined;
    if (segment?.[`${prefix}Y`] !== undefined || segment?.positions?.some(p => p[`${prefix}Y`] !== undefined)) {
      const center = top + h * cy;
      const half = h * position(`${prefix}Height`, segment) / 2 + 28;
      face = [offset + Math.max(0, center - half), offset + Math.min(panelHeight, center + half)];
    }
    const view = <div key={prefix} style={{
      position: 'absolute', top: offset, width, height: panelHeight, overflow: 'hidden',
      borderRadius: rounded ? 16 * overlayScale : 0,
    }}>
      <OffthreadVideo src={src} muted trimBefore={trimBefore} style={{
        position: 'absolute', width: w, height: h, maxWidth: 'none', left, top,
      }}/>
    </div>;
    const splitPanel: SplitPanel = {
      source: [-left / scale, -top / scale, width / scale, panelHeight / scale],
      viewport: [0, offset, width, panelHeight],
      radius: rounded ? 16 * overlayScale : 0,
    };
    const faces = projectFaces(w, h, left, top, offset, panelHeight);
    if (face) faces.push(face);
    return {view, splitPanel, faces};
  }

  const splitGap = Math.round(8 * overlayScale);
  const splitHalf = Math.floor((height - splitGap) / 2);
  const panels = layout === 'single'
    ? [panel('crop', 0, height)]
    : layout === 'split'
      ? [panel('top', 0, splitHalf, true), panel('bottom', splitHalf + splitGap, height - splitHalf - splitGap, true)]
      : [];

  const game = segment && gaming
    ? gamingView(segment, src, srcWidth, srcHeight, width, height, position('cropX', segment),
      kind === 'shake' ? age * fps : Infinity, openingFaces, power) : undefined;
  let faces = game?.faces ?? panels.flatMap(p => p.faces);
  if (layout === 'full' || layout === 'wide') {
    const scale = Math.min(width / srcWidth, height / srcHeight);
    const w = srcWidth * scale, h = srcHeight * scale;
    faces = projectFaces(w, h, (width - w) / 2, (height - h) / 2, 0, height);
  }
  const active = activeCaption(chunks, time);
  const emojiWord = kind === 'sticker' && age < .75 ? event?.word : undefined;
  faces = faces.map(([a, b]) => [(a - height / 2) * zoom + height / 2, (b - height / 2) * zoom + height / 2]);

  // Avoid stacking captions directly over detected burned-in subtitles on wide/full frames.
  const obstacles: Band[] = [...faces];
  if (burnedCaptionBand && (layout === 'full' || layout === 'wide')) {
    const fitScale = Math.min(width / srcWidth, height / srcHeight);
    const vh = srcHeight * fitScale;
    const vTop = (height - vh) / 2;
    obstacles.push([vTop + burnedCaptionBand[0] * vh, vTop + burnedCaptionBand[1] * vh]);
  }

  const hookEnd = Math.min(2.5, durationInFrames / fps);
  const resolvedHookStyle = resolveHookStyle(hookStyle, style);
  const hookVisible = Boolean(hook && showOverlays && resolvedHookStyle !== 'off' && time < hookEnd);
  const [hookBand, setHookBand] = useState<Band | undefined>(undefined);
  const handleHookBand = useCallback((next: Band | undefined) => {
    setHookBand(prev => (prev?.[0] === next?.[0] && prev?.[1] === next?.[1]) ? prev : next);
  }, []);
  const captionObstacles: Band[] = hookVisible && hookBand ? [...obstacles, hookBand] : obstacles;

  return <AbsoluteFill style={{backgroundColor: '#0e1015', overflow: 'hidden', fontFamily: captionFamily, fontWeight: 900}}>
    {videoSrc && <AbsoluteFill style={{
      filter: whip > 0.01 ? `blur(${whip * 6}px)` : undefined,
      transform: `translateX(${shift}px) scale(${zoom})`,
    }}>
      {game?.view}
      {layout === 'full' && <OffthreadVideo muted src={src} style={{width, height, objectFit: 'contain'}}/>}
      {layout === 'wide' && <WideVideo src={src} sw={srcWidth} sh={srcHeight} width={width} height={height}/>}
      {layout === 'split'
        ? <SplitVideo src={src} trimBefore={trimBefore} panels={panels.map(p => p.splitPanel)} width={width} height={height}/>
        : panels.map(p => p.view)}
    </AbsoluteFill>}
    <AbsoluteFill style={{background: 'radial-gradient(ellipse at 50% 44%, transparent 50%, rgba(8,9,14,.22) 100%)', pointerEvents: 'none'}}/>
    {replaying && <AbsoluteFill style={{background: 'radial-gradient(ellipse, transparent 45%, rgba(0,0,0,.24))'}}/>}
    {kind === 'flash' && transition > 0 && <AbsoluteFill style={{background: 'white', opacity: transition * .24}}/>}
    {showOverlays && !replaying && !(game && hookVisible) && <Captions
      chunk={active} emoji={emojiWord} faces={captionObstacles} style={style} family={captionFamily}
      brand={brand} safe={safe}
      preferredY={game?.divider || safe.captionPreferredY}
      scale={overlayScale * (layout === 'stack' ? .76 : 1)}
      isMarked={w => w.marked ?? keywords.has(normalize(w.text))}/>}
    {showOverlays && <HookCard
      hook={hook} hookStyle={hookStyle} hookHighlight={hookHighlight} captionStyle={style}
      family={captionFamily} brand={brand} faces={faces} safe={safe}
      divider={game?.divider ?? 0} gaming={Boolean(game)} overlayScale={overlayScale}
      hookEnd={hookEnd} onBandChange={handleHookBand}/>}
  </AbsoluteFill>;
}

export function Clip(props: ClipProps) {
  const {words, segments, musicSrc, emphasis, format = 'vertical'} = props;
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const frame = useCurrentFrame();
  const safe = safeBounds(format, width, height, props.safeZone);
  const chunks = useMemo(() => chunkWords(words, props.cutFrames ?? [], fps), [words, props.cutFrames, fps]);
  const keywords = useMemo(() => new Set(emphasis.map(normalize)), [emphasis]);
  const speech = useMemo(() => props.speech ?? words.map((w): [number, number] => [w.start, w.end]), [props.speech, words]);
  const transitions = useMemo(() => [...new Set((segments ?? []).slice(1)
    .map(s => Math.ceil(s.start * fps - 1e-7)))], [segments, fps]);
  const marked = useMemo(() => words.filter(w => w.marked ?? keywords.has(normalize(w.text))), [words, keywords]);
  const events = useMemo(() => scheduleEffects(props, fps, marked, transitions), [props, fps, marked, transitions]);
  const cues = useMemo(() => soundCues(fps, durationInFrames, props.hookStyle === 'off' ? '' : props.hook, props.payoffSec,
    events.filter(e => e.kind === 'flash' || e.kind === 'whip').map(e => e.frame),
    marked, chunks, props.hypeFrames, props.replayFrames),
  [fps, durationInFrames, props.hook, props.hookStyle, props.payoffSec, events, marked, chunks, props.hypeFrames, props.replayFrames]);
  const visual = <Visuals {...props} chunks={chunks} keywords={keywords} events={events}/>;
  const loopStart = Math.max(0, durationInFrames - Math.round(.4 * fps));

  return <AbsoluteFill>
    {visual}
    {props.loopFade && durationInFrames > 1 && frame >= loopStart && <AbsoluteFill style={{
      opacity: interpolate(frame, [loopStart, durationInFrames - 1], [0, 1], clamp),
    }}><Freeze frame={0}><Visuals {...props} chunks={chunks} keywords={keywords} events={events} showOverlays={false}/></Freeze></AbsoluteFill>}
    {props.videoSrc && <Audio src={staticFile(props.videoSrc)}/>}
    {cues.map(cue => <Sequence key={cue.frame} from={cue.frame} durationInFrames={fps}>
      <Audio src={staticFile(`sfx/${cue.name}.wav`)} volume={cue.volume}/>
    </Sequence>)}
    {musicSrc && <Audio src={staticFile(musicSrc)} loop loopVolumeCurveBehavior="extend"
      volume={f => musicGain(f, fps, durationInFrames, speech, props.audioEnvelope)}/>}
    {props.brand?.logoSrc && <Img src={props.brand.logoSrc} style={{
      position: 'absolute', right: '5%', top: format === 'vertical' ? safe.top * 0.42 : '4%',
      width: '11%', height: '6%', objectPosition: 'right top', objectFit: 'contain', opacity: .75,
    }}/>}
    {props.brand?.handle && frame >= durationInFrames - fps * 1.5 && <div style={{
      position: 'absolute', bottom: `${safe.handleBottomPct}%`, alignSelf: 'center', maxWidth: '84%',
      overflowWrap: 'anywhere', background: 'rgba(14,15,22,0.88)', color: props.brand.primary,
      borderBottom: `4px solid ${props.brand.accent}`, boxShadow: '0 10px 28px rgba(0,0,0,0.45)',
      fontFamily: `"${props.brand.font}", ${family}`, fontSize: '2.6em', fontWeight: 900,
      padding: '.32em .85em', borderRadius: '.45em',
    }}>{props.brand.handle}</div>}
    <div style={{
      position: 'absolute', top: 0, left: 0, height: 4, opacity: .75,
      background: props.brand?.accent ?? 'linear-gradient(90deg, #ffd43b, #ff825d, #ff68a7)',
      width: `${100 * (frame + 1) / durationInFrames}%`,
    }}/>
  </AbsoluteFill>;
}
