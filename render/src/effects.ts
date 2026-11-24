import type {ClipProps, Word} from './types';

export type Effect = {frame: number; kind: 'replay' | 'shake' | 'flash' | 'whip' | 'sticker' | 'reaction' | 'punch'; word?: Word};
export const intensity = {calm: .42, balanced: 1, hype: 1.35};

export function scheduleEffects(props: ClipProps, fps: number, marked: Word[], layouts: number[]): Effect[] {
  const gap = Math.ceil(fps * (props.effects === 'calm' ? 2.4 : 1.5));
  const events: Effect[] = [];
  const replay = props.replayFrames;
  const allowEmojis = props.emojis ?? (props.style !== 'clean');
  function add(frame: number, kind: Effect['kind'], word?: Word) {
    if (frame < 0 || frame >= props.durationSec * fps) return;
    if (kind !== 'replay' && replay && frame >= replay[0] && frame < replay[1]) return;
    if (events.every(e => Math.abs(e.frame - frame) >= gap)) events.push({frame, kind, word});
  }
  if (replay) add(replay[0], 'replay');
  props.hypeFrames?.forEach(f => add(f, 'shake'));
  layouts.forEach((f, i) => add(f, i % 2 ? 'flash' : 'whip'));
  if (allowEmojis) {
    props.words.filter(w => w.emoji).forEach(w => add(Math.ceil(w.start * fps), 'sticker', w));
  }
  props.reactionFrames?.forEach(f => add(f, 'reaction'));
  const accents = props.emphasisFrames ?? marked.map(w => Math.ceil(w.start * fps));
  accents.forEach(f => add(f, 'punch'));
  return events.sort((a, b) => a.frame - b.frame);
}

/**
 * Compute smooth jump-cut framing disguise (alternating 1.00x <-> 1.09x across silence cuts)
 * plus a gentle narrative push-in during continuous segments.
 */
export function jumpCutZoom(frame: number, cutFrames: number[], fps: number, power: number, enabled: boolean): number {
  if (!enabled) return 1;
  let cutIndex = 0;
  let segmentStart = 0;
  for (const cut of cutFrames) {
    if (cut <= frame) {
      cutIndex += 1;
      segmentStart = cut;
    } else {
      break;
    }
  }
  const base = cutIndex % 2 === 1 ? 1 + 0.085 * Math.min(1.15, power) : 1;
  const elapsed = (frame - segmentStart) / fps;
  // Subtle slow push-in on longer steady holds (>1.5s) keeps energy alive without feeling twitchy.
  const drift = Math.min(0.035, Math.max(0, (elapsed - 1.2) * 0.009)) * Math.min(1, power);
  return base + drift;
}

// Frame is on the output clock, including after the music file loops.
export function musicGain(
  frame: number,
  fps: number,
  frames: number,
  speech: [number, number][],
  audioEnvelope?: number[],
): number {
  const t = frame / fps;
  let gain = .24;
  for (const [start, end] of speech) {
    const distance = Math.max((start - t) / .15, (t - end) / .35, 0);
    gain = Math.min(gain, .12 + .12 * distance);
  }
  if (audioEnvelope && audioEnvelope.length > 0) {
    // 10 Hz RMS envelope catches non-speech laughs, applause, screams, and game bursts.
    const pos = Math.max(0, Math.min(audioEnvelope.length - 1, t * 10));
    const lo = Math.floor(pos);
    const hi = Math.min(audioEnvelope.length - 1, lo + 1);
    const activity = audioEnvelope[lo] + (audioEnvelope[hi] - audioEnvelope[lo]) * (pos - lo);
    const envGain = 0.24 - 0.14 * Math.max(0, Math.min(1, activity));
    gain = Math.min(gain, envGain);
  }
  return gain * Math.max(0, Math.min(1, t / .4, (frames - 1 - frame) / (fps * .6)));
}
