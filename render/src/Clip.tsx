import {getInfo} from '@remotion/google-fonts/Montserrat';
import {useMemo} from 'react';
import {
  AbsoluteFill, OffthreadVideo, cancelRender, continueRender, delayRender, interpolate,
  spring, staticFile, useCurrentFrame, useVideoConfig,
} from 'remotion';
import type {ClipProps, Word} from './types';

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

export const Clip = ({videoSrc, srcWidth, srcHeight, crop, words, emphasis, hook}: ClipProps) => {
  const frame = useCurrentFrame();
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const time = frame / fps;
  const scale = Math.max(height / srcHeight, width / srcWidth);
  const videoWidth = srcWidth * scale;
  const videoHeight = srcHeight * scale;
  const center = srcHeight >= srcWidth || crop.length === 0 ? 0.5 : crop.length === 1
    ? crop[0].x : interpolate(time, crop.map((k) => k.t), crop.map((k) => k.x), clamp);
  const left = Math.min(0, Math.max(width - videoWidth, width / 2 - videoWidth * center));
  const chunks = useMemo(() => chunkWords(words), [words]);
  const active = chunks.find((chunk) => chunk[0].start <= time && time < chunk[chunk.length - 1].end);
  const keywords = useMemo(() => new Set(emphasis.map(normalize)), [emphasis]);
  const enter = (start: number) => spring({fps, frame: frame - start * fps, config: {damping: 15, stiffness: 280}});
  const hookEnd = Math.min(2.6, durationInFrames / fps);
  const fade = interpolate(time, [Math.max(0, hookEnd - 0.25), hookEnd], [1, 0], clamp);

  return <AbsoluteFill style={{backgroundColor: '#191b21', overflow: 'hidden', fontFamily, fontWeight: 900}}>
    {videoSrc && <OffthreadVideo src={staticFile(videoSrc)} style={{
      position: 'absolute', width: videoWidth, height: videoHeight, maxWidth: 'none',
      top: (height - videoHeight) / 2, transform: `translateX(${left}px)`,
    }}/>}
    {active && <div style={{
      position: 'absolute', top: '68%', left: '4%', width: '92%', textAlign: 'center',
      transform: `translateY(-50%) scale(${0.86 + 0.14 * enter(active[0].start)})`,
      fontSize: 88, lineHeight: 1.18, textTransform: 'uppercase', color: 'white',
      WebkitTextStroke: '14px black', paintOrder: 'stroke', textShadow: '0 6px 14px #0009',
    }}>
      {active.map((word, i) => {
        const spoken = word.start <= time && time < word.end;
        const marked = keywords.has(normalize(word.text));
        return <span key={i}>{i > 0 && ' '}<span style={{
          display: 'inline-block', maxWidth: '100%', overflowWrap: 'anywhere',
          color: marked ? '#3CFF7A' : spoken ? '#FFE600' : 'white',
          fontSize: marked ? '1.15em' : undefined,
          transform: spoken ? `scale(${0.8 + 0.2 * enter(word.start)})` : undefined,
        }}>{word.text}</span></span>;
      })}
    </div>}
    {hook && time < hookEnd && <div style={{
      position: 'absolute', top: '18%', width: '100%', textAlign: 'center', perspective: 1200,
      transform: 'translateY(-50%)',
    }}>
      <div style={{
        display: 'inline-block', maxWidth: '84%', backgroundColor: 'white', color: 'black',
        padding: '22px 38px', borderRadius: 30, fontSize: 66, lineHeight: 1.12,
        overflowWrap: 'anywhere', opacity: fade,
        transform: `rotateX(${-90 * (1 - enter(0))}deg) scale(${0.9 + fade * 0.1})`,
      }}>{hook}</div>
    </div>}
    <div style={{position: 'absolute', bottom: 0, left: 0, height: 8, background: 'white',
      opacity: 0.85, width: `${100 * (frame + 1) / durationInFrames}%`}}/>
  </AbsoluteFill>;
};
