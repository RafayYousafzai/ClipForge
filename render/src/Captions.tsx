import {interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {hasCaptionText} from './timeline';
import type {SafeBounds} from './safeZone';
import type {CaptionStyle, ClipProps, Word} from './types';

type Palette = {
  accent: string;
  emphasis: string;
  ink: string;
  size: number;
  uppercase: boolean;
  revealAll: boolean;
  pillBack?: boolean;
  boxActive?: boolean;
  tilt?: number;
  serifEmphasis?: boolean;
  fontOverride?: string;
  weight: number;
  stroke: number;
  shadow: string;
};

const palettes: Record<CaptionStyle, Palette> = {
  // Viral Creator / Hormozi Karaoke: full phrase upfront, vibrant pop highlight, crisp deep shadow.
  bold: {
    accent: '#ffd43b',
    emphasis: '#4ade80',
    ink: '#14120c',
    size: 84,
    uppercase: true,
    revealAll: true,
    boxActive: false,
    weight: 900,
    stroke: 6,
    shadow: '0 6px 0 #0c0d12, 0 12px 24px rgba(0,0,0,0.75)',
  },
  // Editorial Clean (Iman Gadzhi / Diary of a CEO): sentence-case, italic serif emphasis, zero box clutter.
  clean: {
    accent: '#ffe082',
    emphasis: '#ffe082',
    ink: '#ffffff',
    size: 68,
    uppercase: false,
    revealAll: true,
    serifEmphasis: true,
    fontOverride: '"Avenir Next", "Helvetica Neue", Montserrat, sans-serif',
    weight: 700,
    stroke: 0,
    shadow: '0 4px 18px rgba(0,0,0,0.85), 0 1px 4px rgba(0,0,0,0.9)',
  },
  // Soft Pill (Ali Abdaal / modern dark frosted bar): full phrase inside translucent pill, tight accent badge on active word.
  pill: {
    accent: '#ffd43b',
    emphasis: '#5afae4',
    ink: '#121318',
    size: 66,
    uppercase: false,
    revealAll: true,
    pillBack: true,
    boxActive: true,
    fontOverride: '"Avenir Next", Montserrat, sans-serif',
    weight: 800,
    stroke: 0,
    shadow: '0 2px 6px rgba(0,0,0,0.55)',
  },
  // Kinetic Hype (Gaming / High-Energy): giant condensed pop with punchy active badge & tilt.
  kinetic: {
    accent: '#ffce32',
    emphasis: '#ff5d73',
    ink: '#14120a',
    size: 98,
    uppercase: true,
    revealAll: false,
    boxActive: true,
    tilt: 1.6,
    fontOverride: '"DIN Condensed", "Avenir Next Condensed", Impact, Montserrat, sans-serif',
    weight: 900,
    stroke: 6,
    shadow: '0 6px 0 #111116, 0 14px 26px rgba(0,0,0,0.82)',
  },
  // Upgraded Neon: crisp full-phrase karaoke with controlled cyan/violet active glow.
  neon: {
    accent: '#5afae4',
    emphasis: '#f472b6',
    ink: '#071f2c',
    size: 80,
    uppercase: true,
    revealAll: true,
    boxActive: false,
    weight: 900,
    stroke: 5,
    shadow: '0 4px 0 #1f1035, 0 0 22px rgba(188,101,255,0.65), 0 10px 22px rgba(0,0,0,0.75)',
  },
};

const speakerAccents: Partial<Record<CaptionStyle, string[]>> = {
  bold: ['#ffd43b', '#60a5fa', '#4ade80', '#fb7185', '#f59e0b', '#c084fc'],
  kinetic: ['#ffce32', '#38bdf8', '#4ade80', '#fb7185', '#f97316', '#c084fc'],
  neon: ['#5afae4', '#c084fc', '#60a5fa', '#f472b6', '#86efac', '#fde047'],
};

export type Band = [number, number];

// Choose the nearest clear space inside the safe band. Minimize overlap if frame is tight.
export function anchor(preferred: number, half: number, minY: number, maxY: number, faces: Band[]) {
  const lo = minY + half;
  const hi = Math.max(lo, maxY - half);
  const choices = [preferred, ...faces.flatMap(([a, b]) => [a - half - 12, b + half + 12])]
    .map(y => Math.max(lo, Math.min(hi, y)));
  const cost = (y: number) => Math.abs(y - preferred) + 1000 * faces.reduce(
    (sum, [a, b]) => sum + Math.max(0, Math.min(y + half, b) - Math.max(y - half, a)), 0);
  return choices.reduce((best, y) => cost(y) < cost(best) ? y : best);
}

function readableInk(color: string) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(color.slice(i, i + 2), 16));
  return .299 * r + .587 * g + .114 * b > 145 ? '#121318' : '#ffffff';
}

let measure: CanvasRenderingContext2D | null;

export function Captions({chunk = [], emoji, faces, style, family, brand, safe, preferredY, scale, isMarked}: {
  chunk?: Word[];
  emoji?: Word;
  faces: Band[];
  style: CaptionStyle;
  brand?: ClipProps['brand'];
  family: string;
  safe: SafeBounds;
  preferredY: number;
  scale: number;
  isMarked: (word: Word) => boolean;
}) {
  const frame = useCurrentFrame();
  const {fps, width} = useVideoConfig();
  const palette = palettes[style] ?? palettes.bold;
  const effectiveFamily = brand ? `"${brand.font}", ${family}` : (palette.fontOverride ?? family);
  const size = palette.size * scale;
  const lineHeight = size * (palette.pillBack ? 1.24 : 1.18);
  const available = Math.min(safe.captionWidth, width * 0.86);
  const chunkStartFrame = chunk.length ? Math.ceil(chunk[0].start * fps) : 0;
  const chunkAge = Math.max(0, frame - chunkStartFrame);
  const chunkEnter = spring({fps, frame: chunkAge, config: {mass: 0.55, damping: 12, stiffness: 280}});

  measure ??= document.createElement('canvas').getContext('2d')!;
  measure.font = `${palette.weight} ${size}px ${effectiveFamily}`;
  const widths = chunk.map(w => {
    const label = palette.uppercase ? w.text.toUpperCase() : w.text;
    return measure!.measureText(label).width + (palette.boxActive ? 0.24 : 0.12) * size;
  });
  const gap = size * (palette.pillBack ? 0.21 : 0.28);
  const rowWidth = (items: number[]) => items.reduce((sum, n) => sum + widths[n], 0) + gap * (items.length - 1);
  const indices = chunk.map((_, i) => i);
  let rows = [indices];
  if (indices.length > 1 && rowWidth(indices) > available) {
    const splits = indices.slice(1).map(i => [indices.slice(0, i), indices.slice(i)]);
    rows = splits.reduce((a, b) => Math.max(...a.map(rowWidth)) <= Math.max(...b.map(rowWidth)) ? a : b);
  }
  const half = rows.length * lineHeight / 2 + (palette.pillBack ? 26 : 18) * scale;
  const y = anchor(preferredY, half, safe.top, safe.bottom, faces);
  const emojiAge = emoji ? frame / fps - emoji.start : 0;
  const bounce = (age: number) => spring({fps, frame: age, config: {mass: .65, damping: 10, stiffness: 270}});

  return <>
    {emoji && <div style={{
      position: 'absolute', width, textAlign: 'center',
      top: anchor(y - half - 70 * scale, 80 * scale, safe.top, safe.bottom, [...faces, [y - half, y + half]]),
      fontSize: 100 * scale, lineHeight: 1,
      opacity: interpolate(emojiAge, [.43, .75], [1, 0], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'}),
      transform: `translateY(calc(-50% - ${20 * scale * emojiAge}px)) rotate(${8 * Math.sin(emojiAge * 16)}deg) scale(${.4 + .6 * bounce(emojiAge * fps)})`,
    }}>{emoji.emoji}</div>}
    {chunk.length > 0 && <div style={{
      position: 'absolute', top: y, left: '50%',
      transform: `translate(-50%, -50%) scale(${palette.revealAll ? 0.94 + 0.06 * chunkEnter : 1})`,
      width: palette.pillBack ? 'max-content' : width,
      maxWidth: palette.pillBack ? available + 44 * scale : width,
      padding: palette.pillBack ? `${14 * scale}px ${26 * scale}px` : undefined,
      borderRadius: palette.pillBack ? 24 * scale : undefined,
      background: palette.pillBack ? 'rgba(11, 12, 18, 0.78)' : undefined,
      border: palette.pillBack ? '1.5px solid rgba(255,255,255,0.14)' : undefined,
      boxShadow: palette.pillBack ? '0 14px 36px rgba(0,0,0,0.48)' : undefined,
      fontFamily: effectiveFamily, fontWeight: palette.weight, fontSize: size,
      lineHeight: palette.pillBack ? 1.24 : 1.18,
      letterSpacing: palette.uppercase ? '0.01em' : '-0.02em',
      textTransform: palette.uppercase ? 'uppercase' : 'none',
      color: brand?.primary ?? '#ffffff',
      WebkitTextStroke: palette.stroke ? `${palette.stroke * scale}px #0f1016` : undefined,
      paintOrder: palette.stroke ? 'stroke' : undefined,
      textShadow: palette.shadow,
    }}>
      {rows.map(row => <div key={row[0]} style={{
        height: lineHeight, display: 'flex', gap, justifyContent: 'center', alignItems: 'center',
        transform: `scaleX(${Math.min(1, available / Math.max(1, rowWidth(row)))})`,
      }}>
        {row.map(i => {
          const word = chunk[i];
          const marked = isMarked(word);
          const speakerList = speakerAccents[style];
          const speakerColor = word.speaker && speakerList ? speakerList[(word.speaker - 1) % speakerList.length] : undefined;
          const accent = brand?.accent ?? (marked ? palette.emphasis : (speakerColor ?? palette.accent));
          const age = frame - Math.ceil(word.start * fps);
          const spoken = age >= 0 && frame < word.end * fps && hasCaptionText(word.text);
          const popStrength = word.text.length >= 7 ? 0.08 : 0.12;
          const wordPop = spoken ? 1 + popStrength * bounce(Math.max(0, age)) : (marked && age >= 0 ? 1.03 : 1);
          const progressiveOpacity = palette.revealAll
            ? (age < 0 ? (style === 'clean' ? 0.72 : 0.90) : 1)
            : interpolate(age, [-1, 3], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
          const progressiveY = palette.revealAll ? 0 : interpolate(age, [0, 4], [10 * scale, 0], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
          const useSerif = Boolean(palette.serifEmphasis && (marked || spoken));
          const useBox = Boolean(palette.boxActive && spoken);

          return <span key={i} style={{
            visibility: !palette.revealAll && age < 0 ? 'hidden' : 'visible',
            opacity: progressiveOpacity,
            flexShrink: 0, whiteSpace: 'pre',
            fontFamily: useSerif ? '"Didot", "Baskerville", Georgia, serif' : undefined,
            fontStyle: useSerif ? 'italic' : undefined,
            fontWeight: useSerif ? 700 : undefined,
            background: useBox ? accent : undefined,
            color: useBox
              ? (brand ? readableInk(accent) : palette.ink)
              : spoken
                ? accent
                : (marked && age >= 0 ? palette.emphasis : (brand?.primary ?? '#ffffff')),
            padding: useBox ? '0.02em 0.14em' : '0 0.04em',
            borderRadius: useBox ? '0.18em' : undefined,
            WebkitTextStroke: useBox ? '0' : undefined,
            boxShadow: useBox ? `0 0 22px ${accent}55` : undefined,
            textShadow: useBox
              ? 'none'
              : spoken && (style === 'bold' || style === 'neon')
                ? `${palette.shadow}, 0 0 24px ${accent}66`
                : palette.shadow,
            transform: `translateY(${progressiveY}px) scale(${wordPop}) rotate(${useBox && palette.tilt ? palette.tilt * (i % 2 ? 1 : -1) : 0}deg)`,
          }}>{word.text}</span>;
        })}
      </div>)}
    </div>}
  </>;
}
