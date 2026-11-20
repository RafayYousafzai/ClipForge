import type {ClipProps, Word} from './types';

export type Effect = {frame: number; kind: 'replay' | 'shake' | 'flash' | 'whip' | 'sticker' | 'reaction' | 'punch'; word?: Word};
export const intensity = {calm: .42, balanced: 1, hype: 1.35};

export function scheduleEffects(props: ClipProps, fps: number, marked: Word[], layouts: number[]): Effect[] {
  const gap = Math.ceil(fps * (props.effects === 'calm' ? 2.4 : 1.5));
  const events: Effect[] = [];
  const replay = props.replayFrames;
  function add(frame: number, kind: Effect['kind'], word?: Word) {
    if (frame < 0 || frame >= props.durationSec * fps) return;
    if (kind !== 'replay' && replay && frame >= replay[0] && frame < replay[1]) return;
    if (events.every(e => Math.abs(e.frame - frame) >= gap)) events.push({frame, kind, word});
  }
  if (replay) add(replay[0], 'replay');
  props.hypeFrames?.forEach(f => add(f, 'shake'));
  layouts.forEach((f, i) => add(f, i % 2 ? 'flash' : 'whip'));
  props.words.filter(w => w.emoji).forEach(w => add(Math.ceil(w.start * fps), 'sticker', w));
  props.reactionFrames?.forEach(f => add(f, 'reaction'));
  const accents = props.emphasisFrames ?? marked.map(w => Math.ceil(w.start * fps));
  accents.forEach(f => add(f, 'punch'));
  return events.sort((a, b) => a.frame - b.frame);
}

// Frame is on the output clock, including after the music file loops.
export function musicGain(frame: number, fps: number, frames: number, speech: [number, number][]): number {
  const t = frame / fps;
  let gain = .24;
  for (const [start, end] of speech) {
    const distance = Math.max((start - t) / .15, (t - end) / .35, 0);
    gain = Math.min(gain, .12 + .12 * distance);
  }
  return gain * Math.max(0, Math.min(1, t / .4, (frames - 1 - frame) / (fps * .6)));
}
