import {getInfo} from '@remotion/google-fonts/Montserrat';
import {useMemo} from 'react';
import {
  AbsoluteFill, Audio, Freeze, Sequence, OffthreadVideo, cancelRender, continueRender, delayRender, interpolate,
  spring, staticFile, useCurrentFrame, useVideoConfig,
} from 'remotion';
import {Captions, type Band} from './Captions';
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

function chunkWords(words: Word[]): Word[][] {
  const chunks: Word[][] = [];
  for (const word of words) {
    const group = chunks.at(-1);
    const last = group?.at(-1);
    if (!group || !last || group.length === 3 || /[.,!?;:…]["'”’)]*$/.test(last.text)
        || word.start - last.end > 0.35) {
      chunks.push([word]);
    } else {
      group.push(word);
    }
  }
  return chunks;
}

const normalize = (text: string) => text.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');

const family = `${fontFamily}, "Kohinoor Devanagari", "Noto Sans Devanagari", sans-serif`;
const grain = `url("data:image/svg+xml,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128"><filter id="n"><feTurbulence type="fractalNoise" baseFrequency=".82" numOctaves="2" stitchTiles="stitch"/></filter><rect width="100%" height="100%" filter="url(#n)"/></svg>')}")`;

type VisualProps = ClipProps & {
  chunks: Word[][];
  transitions: number[];
  keywords: Set<string>;
};

function Visuals({format = 'vertical', videoSrc, srcWidth, srcHeight, crop = [], segments, hookFrame = 0, words, hook,
  cutFrames = [], hypeFrames = [], style = 'bold', chunks, transitions, keywords}: VisualProps) {
  const frame = useCurrentFrame();
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const time = frame / fps;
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
    return {view, face};
  }
  const panels = layout === 'single' ? [panel('crop', 0, height)] : layout === 'split'
    ? [panel('top', 0, height / 2), panel('bottom', height / 2, height / 2)] : [];
  const peakFrame = hypeFrames.filter(f => f <= frame).at(-1)
  const impactAge = peakFrame === undefined ? Infinity : frame - peakFrame
  const game = segment && ['gameplay', 'stack', 'pip'].includes(layout)
    ? gamingView(segment, src, srcWidth, srcHeight, width, height, position('cropX', segment), impactAge) : undefined;
  const faces = game?.faces ?? panels.flatMap(p => p.face ? [p.face] : []);
  const active = chunks.find(chunk => chunk[0].start <= time && time < chunk[chunk.length - 1].end);
  const emojiWord = words.filter(w => w.emoji && w.start <= time && time < w.start + .75).at(-1);
  const switchIndex = transitions.filter(f => f <= frame).length - 1;
  const switchAge = frame - transitions[switchIndex];
  const strength = switchAge < 4 ? (4 - switchAge) / 4 : 0;
  const blur = switchIndex % 2 === 0 ? strength : 0;
  const enter = (start: number) => spring({fps, frame: frame - start * fps, config: {damping: 15, stiffness: 280}});
  const hookEnd = Math.min(1.5, durationInFrames / fps);
  const fade = interpolate(time, [Math.max(0, hookEnd - 0.25), hookEnd], [1, 0], clamp);

  return <AbsoluteFill style={{backgroundColor: '#191b21', overflow: 'hidden', fontFamily: family, fontWeight: 900}}>
    {videoSrc && <AbsoluteFill style={{filter: `contrast(1.08) saturate(1.15) sepia(.05) blur(${blur * 6}px)`,
      transform: game || landscape ? undefined : `scale(${1 + blur * .055})`}}>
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
    <AbsoluteFill style={{backgroundImage: grain, backgroundPosition: `${frame * 31 % 128}px ${frame * 53 % 128}px`, opacity: .045}}/>
    {switchIndex % 2 === 1 && strength > 0 && <AbsoluteFill style={{background: 'white', opacity: strength * .39}}/>}
    <Captions chunk={active} emoji={emojiWord} faces={faces} style={style} family={family}
      preferredY={game?.divider || height * (landscape ? .76 : .68)} scale={overlayScale * (layout === 'stack' ? .74 : 1)}
      isMarked={w => w.marked ?? keywords.has(normalize(w.text))}/>
    {hook && time < hookEnd && <div style={{
      position: 'absolute', top: landscape ? '5%' : game?.divider ? '48%' : '18%', left: landscape ? '4%' : 0,
      width: landscape ? '70%' : '100%', textAlign: landscape ? 'left' : 'center', perspective: 1200,
      transform: landscape ? undefined : 'translateY(-50%)',
    }}>
      <div style={{
        display: 'inline-block', maxWidth: '84%', backgroundColor: 'white', color: 'black',
        padding: `${22 * overlayScale}px ${38 * overlayScale}px`, borderRadius: 30 * overlayScale, fontSize: 66 * 1.3 * overlayScale, lineHeight: 1.12,
        overflowWrap: 'anywhere', opacity: fade,
        transform: `rotateX(${-12 * (1 - enter(0))}deg) scale(${1.15 - 0.15 * enter(0)})`,
      }}>{hook}</div>
    </div>}
    <div style={{position: 'absolute', bottom: 0, left: 0, height: 8, background: 'linear-gradient(90deg, #ffce32, #ff825d, #ff68a7)',
      opacity: 0.85, width: `${100 * (frame + 1) / durationInFrames}%`}}/>
  </AbsoluteFill>;
}

export function Clip(props: ClipProps) {
  const {words, segments, musicSrc, emphasis} = props;
  const {fps, durationInFrames} = useVideoConfig();
  const frame = useCurrentFrame();
  const chunks = useMemo(() => chunkWords(words), [words]);
  const keywords = useMemo(() => new Set(emphasis.map(normalize)), [emphasis]);
  // Each pipeline segment begins a new layout or tracked subject, even for single-to-single cuts.
  const transitions = useMemo(() => [...new Set((segments ?? []).slice(1)
    .map(s => Math.ceil(s.start * fps - 1e-7)))], [segments, fps]);
  const cues = useMemo(() => soundCues(fps, durationInFrames, props.hook, props.payoffSec, transitions,
    words.filter(w => w.marked ?? keywords.has(normalize(w.text))), chunks, props.hypeFrames),
  [fps, durationInFrames, props.hook, props.payoffSec, transitions, words, keywords, chunks, props.hypeFrames]);
  const visual = <Visuals {...props} chunks={chunks} keywords={keywords} transitions={transitions}/>;
  const loopStart = Math.max(0, durationInFrames - Math.round(.4 * fps));
  return <AbsoluteFill>
    {visual}
    {durationInFrames > 1 && frame >= loopStart && <AbsoluteFill style={{
      opacity: interpolate(frame, [loopStart, durationInFrames - 1], [0, 1], clamp),
    }}><Freeze frame={0}>{visual}</Freeze></AbsoluteFill>}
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
