import {getInfo} from '@remotion/google-fonts/Montserrat';
import {useMemo} from 'react';
import {
  AbsoluteFill, Audio, Sequence, OffthreadVideo, cancelRender, continueRender, delayRender, interpolate,
  spring, staticFile, useCurrentFrame, useVideoConfig,
} from 'remotion';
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

const palettes = {
  bold: {box: '#ffce32', ink: '#17130a', size: 82, shadow: '0 4px #25201a, 0 8px #100d0a, 0 12px 18px #000a'},
  clean: {box: '#f9f7f1', ink: '#18202a', size: 72, shadow: '0 2px #26303a, 0 5px 10px #000b'},
  neon: {box: '#5afae4', ink: '#071f2c', size: 80, shadow: '0 3px #412269, 0 6px #26103e, 0 0 18px #bc65ff'},
};

export const Clip = ({videoSrc, srcWidth, srcHeight, crop = [], segments, hookFrame = 0, words, emphasis, hook, cutFrames = [], style = 'bold', musicSrc}: ClipProps) => {
  const frame = useCurrentFrame();
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const time = frame / fps;
  const palette = palettes[style];
  const keywords = useMemo(() => new Set(emphasis.map(normalize)), [emphasis]);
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
  const legacyCenter = crop.length > 1
    ? interpolate(time, crop.map(k => k.t), crop.map(k => k.x), clamp) : crop[0]?.x ?? .5;
  function position(key: 'cropX' | 'cropY' | 'topX' | 'topY' | 'bottomX' | 'bottomY', shot?: Segment) {
    const points = shot?.positions;
    if (points && points.length > 1) {
      const next = points.findIndex(p => p.t > time);
      if (next < 0) return points[points.length - 1][key] ?? .5;
      if (next === 0) return points[0][key] ?? .5;
      const a = points[next - 1], b = points[next];
      const from = a[key] ?? .5, to = b[key] ?? .5;
      return Math.abs(to - from) > .035 ? from : interpolate(time, [a.t, b.t], [from, to], clamp);
    }
    return shot?.[key] ?? (key === 'cropX' ? legacyCenter : .5);
  }
  const src = staticFile(videoSrc);
  const trimBefore = frame === 0 ? hookFrame : 0;
  function panel(panelHeight: number, y: number, centerX: number, centerY: number) {
    const scale = Math.max(width / srcWidth, panelHeight / srcHeight) * zoom;
    const w = srcWidth * scale, h = srcHeight * scale;
    return <div style={{position: 'absolute', top: y, width, height: panelHeight, overflow: 'hidden'}}>
      <OffthreadVideo src={src} muted trimBefore={trimBefore} style={{
        position: 'absolute', width: w, height: h, maxWidth: 'none',
        left: Math.min(0, Math.max(width - w, width / 2 - w * centerX)),
        top: Math.min(0, Math.max(panelHeight - h, panelHeight / 2 - h * centerY)),
      }}/>
    </div>;
  }
  const chunks = useMemo(() => chunkWords(words), [words]);
  const active = chunks.find((chunk) => chunk[0].start <= time && time < chunk[chunk.length - 1].end);
  const emojiWord = words.filter(w => w.emoji && w.start <= time && time < w.start + 0.55).at(-1);
  const enter = (start: number) => spring({fps, frame: frame - start * fps, config: {damping: 15, stiffness: 280}});
  const hookEnd = Math.min(1.5, durationInFrames / fps);
  const fade = interpolate(time, [Math.max(0, hookEnd - 0.25), hookEnd], [1, 0], clamp);

  return <AbsoluteFill style={{backgroundColor: '#191b21', overflow: 'hidden', fontFamily: `${fontFamily}, "Kohinoor Devanagari", "Noto Sans Devanagari", sans-serif`, fontWeight: 900}}>
    {videoSrc && <>
      <Audio src={src}/>
      {layout === 'wide' && <>
        <OffthreadVideo muted src={src} style={{width, height, objectFit: 'cover', filter: 'blur(36px)', transform: 'scale(1.12)'}}/>
        <OffthreadVideo muted src={src} style={{position: 'absolute', width, height, objectFit: 'contain'}}/>
      </>}
      {layout === 'single' && panel(height, 0, position('cropX', segment), position('cropY', segment))}
      {layout === 'split' && <>
        {panel(height / 2, 0, position('topX', segment), position('topY', segment))}
        {panel(height / 2, height / 2, position('bottomX', segment), position('bottomY', segment))}
        <div style={{position: 'absolute', top: height / 2 - 2, width, height: 4, background: 'white'}}/>
      </>}
    </>}
    {beats.map(f => <Sequence key={f} from={f} durationInFrames={9}>
      <Audio src={staticFile('sfx/whoosh.wav')} volume={f === 0 ? 0.35 : 0.22}/>
    </Sequence>)}
    {words.map((w, i) => w.emoji && <Sequence key={i} from={Math.round(w.start * fps)} durationInFrames={4}>
      <Audio src={staticFile('sfx/pop.wav')} volume={0.25}/>
    </Sequence>)}
    {musicSrc && <Audio src={staticFile(musicSrc)} loop volume={() => {
      const distance = words.reduce((gap, w) => Math.min(gap, Math.max(w.start - time, time - w.end, 0)), 1);
      return interpolate(distance, [0, 0.3], [0.12, 0.21], clamp);
    }}/>}
    {emojiWord && <div style={{position: 'absolute', top: '55%', width: '100%', textAlign: 'center',
      fontSize: 115, transform: `scale(${0.7 + 0.3 * enter(emojiWord.start)})`}}>{emojiWord.emoji}</div>}
    {active && <div style={{
      position: 'absolute', top: layout === 'split' ? '50%' : '68%', left: '4%', width: '92%', textAlign: 'center',
      transform: `translateY(-50%) scale(${0.86 + 0.14 * enter(active[0].start)})`,
      fontSize: palette.size * 1.15, lineHeight: 1.18, textTransform: 'uppercase', color: 'white',
      WebkitTextStroke: '5px #171820', paintOrder: 'stroke', textShadow: palette.shadow,
    }}>
      {active.map((word, i) => {
        const spoken = word.start <= time && time < word.end;
        if (word.start > time) return null;
        const marked = word.marked ?? keywords.has(normalize(word.text));
        const progress = enter(word.start);
        const age = frame - word.start * fps;
        return <span key={i}>{i > 0 && ' '}<span style={{
          display: 'inline-block', maxWidth: '100%', overflowWrap: 'anywhere',
          background: spoken ? palette.box : undefined, color: spoken ? palette.ink : 'white',
          padding: '0 0.09em', borderRadius: '0.17em', WebkitTextStroke: spoken ? '0' : undefined,
          textShadow: spoken ? '0 2px 1px #0002' : palette.shadow,
          transform: `translateX(${marked && age < 7 ? Math.sin(age * 2.1) * (7 - age) * 0.6 : 0}px)
            scale(${marked ? 1.4 - 0.4 * progress : 0.72 + 0.28 * progress})`,
        }}>{word.text}</span></span>;
      })}
    </div>}
    {hook && time < hookEnd && <div style={{
      position: 'absolute', top: '18%', width: '100%', textAlign: 'center', perspective: 1200,
      transform: 'translateY(-50%)',
    }}>
      <div style={{
        display: 'inline-block', maxWidth: '84%', backgroundColor: 'white', color: 'black',
        padding: '22px 38px', borderRadius: 30, fontSize: 66 * 1.3, lineHeight: 1.12,
        overflowWrap: 'anywhere', opacity: fade,
        transform: `rotateX(${-12 * (1 - enter(0))}deg) scale(${1.15 - 0.15 * enter(0)})`,
      }}>{hook}</div>
    </div>}
    <div style={{position: 'absolute', bottom: 0, left: 0, height: 8, background: 'white',
      opacity: 0.85, width: `${100 * (frame + 1) / durationInFrames}%`}}/>
  </AbsoluteFill>;
};
