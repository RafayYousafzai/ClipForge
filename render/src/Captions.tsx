import {interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {hasCaptionText} from './timeline';
import type {ClipProps, Word} from './types';

const palettes = {
  bold: {box: '#ffce32', ink: '#17130a', size: 82, shadow: '0 4px #25201a, 0 8px #100d0a, 0 12px 18px #000a'},
  clean: {box: '#f9f7f1', ink: '#18202a', size: 72, shadow: '0 2px #26303a, 0 5px 10px #000b'},
  neon: {box: '#5afae4', ink: '#071f2c', size: 80, shadow: '0 3px #412269, 0 6px #26103e, 0 0 18px #bc65ff'},
};

const speakerBoxes = {
  bold: ['#ffce32', '#ffb98f', '#f4d890', '#ffb7be', '#e6d69e', '#fbc491'],
  neon: ['#5afae4', '#c3a8ff', '#92d8ff', '#ffb0e1', '#adf0a1', '#f4d996'],
};

export type Band = [number, number];

// Choose the nearest clear space. For an extreme close-up, minimize the overlap.
function anchor(preferred: number, half: number, height: number, faces: Band[]) {
  const choices = [preferred, ...faces.flatMap(([a, b]) => [a - half, b + half])]
    .map(y => Math.max(half + 16, Math.min(height - half - 16, y)));
  const cost = (y: number) => Math.abs(y - preferred) + 1000 * faces.reduce(
    (sum, [a, b]) => sum + Math.max(0, Math.min(y + half, b) - Math.max(y - half, a)), 0);
  return choices.reduce((best, y) => cost(y) < cost(best) ? y : best);
}

function readableInk(color: string) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(color.slice(i, i + 2), 16));
  return .299 * r + .587 * g + .114 * b > 145 ? '#151515' : '#ffffff';
}

let measure: CanvasRenderingContext2D | null;
export function Captions({chunk = [], emoji, faces, style, family, brand, preferredY, scale, isMarked}: {
  chunk?: Word[]; emoji?: Word; faces: Band[]; style: NonNullable<ClipProps['style']>;
  brand?: ClipProps['brand']; family: string; preferredY: number; scale: number; isMarked: (word: Word) => boolean;
}) {
  const frame = useCurrentFrame();
  const {fps, height, width} = useVideoConfig();
  const palette = palettes[style];
  const size = palette.size * 1.15 * scale;
  const lineHeight = size * 1.18;
  const available = width * .89;
  measure ??= document.createElement('canvas').getContext('2d')!;
  measure.font = `900 ${size}px ${family}`;
  const widths = chunk.map(w => measure!.measureText(w.text.toUpperCase()).width + .18 * size);
  const gap = size * .19;
  const rowWidth = (items: number[]) => items.reduce((sum, n) => sum + widths[n], 0) + gap * (items.length - 1);
  const indices = chunk.map((_, i) => i);
  let rows = [indices];
  if (indices.length > 1 && rowWidth(indices) > available) {
    const splits = indices.slice(1).map(i => [indices.slice(0, i), indices.slice(i)]);
    rows = splits.reduce((a, b) => Math.max(...a.map(rowWidth)) <= Math.max(...b.map(rowWidth)) ? a : b);
  }
  const half = rows.length * lineHeight / 2 + 19 * scale;
  const y = anchor(preferredY, half, height, faces);
  const emojiAge = emoji ? frame / fps - emoji.start : 0;
  const bounce = (age: number) => spring({fps, frame: age, config: {mass: .65, damping: 9, stiffness: 270}});
  return <>
    {emoji && <div style={{position: 'absolute', width, textAlign: 'center',
      top: anchor(y - half - 74 * scale, 85 * scale, height, [...faces, [y - half, y + half]]),
      fontSize: 108 * scale, lineHeight: 1, opacity: interpolate(emojiAge, [.43, .75], [1, 0], {extrapolateLeft: 'clamp'}),
      transform: `translateY(calc(-50% - ${20 * scale * emojiAge}px)) rotate(${9 * Math.sin(emojiAge * 16)}deg) scale(${.4 + .6 * bounce(emojiAge * fps)})`,
    }}>{emoji.emoji}</div>}
    {chunk.length > 0 && <div style={{position: 'absolute', top: y, width, transform: 'translateY(-50%)',
      fontSize: size, lineHeight: 1.18, textTransform: 'uppercase', color: 'white',
      WebkitTextStroke: `${5 * scale}px #171820`, paintOrder: 'stroke', textShadow: palette.shadow}}>
      {rows.map(row => <div key={row[0]} style={{height: lineHeight, display: 'flex', gap, justifyContent: 'center',
        transform: `scaleX(${Math.min(1, available / rowWidth(row))})`}}>
        {row.map(i => {
          const word = chunk[i];
          const box = brand?.accent ?? (style !== 'clean' && word.speaker
            ? speakerBoxes[style][word.speaker - 1] ?? palette.box : palette.box);
          const age = frame - Math.ceil(word.start * fps);
          const spoken = age >= 0 && frame < word.end * fps && hasCaptionText(word.text);
          const scale = isMarked(word) ? interpolate(age, [0, 2, 5, 8], [.88, 1.16, .98, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'})
            : .76 + .24 * bounce(Math.max(0, age));
          return <span key={i} style={{visibility: age < 0 ? 'hidden' : 'visible', flexShrink: 0, whiteSpace: 'pre',
            background: spoken ? box : undefined, color: spoken ? (brand ? readableInk(box) : palette.ink) : brand?.primary ?? 'white',
            padding: '0 .09em', borderRadius: '.17em', WebkitTextStroke: spoken ? '0' : undefined,
            boxShadow: spoken ? `0 0 21px ${box}64` : undefined,
            textShadow: spoken ? '0 2px 1px #0002' : palette.shadow,
            transform: `scale(${scale}) rotate(${spoken ? 1.7 * (i % 2 ? 1 : -1) : 0}deg)`,
          }}>{word.text}</span>;
        })}
      </div>)}
    </div>}
  </>;
}
