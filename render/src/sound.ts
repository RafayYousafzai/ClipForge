import type {Word} from './types';

const volume = {'bass-hit': .29, rewind: .28, riser: .18, whoosh: .19, pop: .17, click: .055};
type Cue = {frame: number; name: keyof typeof volume; volume: number};

export function soundCues(fps: number, duration: number, hook: string, payoff: number | undefined,
  transitions: number[], marked: Word[], chunks: Word[][], hypeFrames: number[] = [], replayFrames?: [number, number]): Cue[] {
  const cues: Cue[] = [];
  function add(frame: number, name: Cue['name']) {
    if (frame >= 0 && frame < duration && cues.every(c => Math.abs(c.frame - frame) >= 2 * fps)) {
      cues.push({frame, name, volume: volume[name]});
    }
  }
  if (replayFrames) {
    add(replayFrames[0], 'rewind');
    // Allow the attack to land inside the clip when a replay closes the edit.
    const hit = replayFrames[1] < duration ? replayFrames[1] : duration - Math.ceil(.12 * fps);
    cues.push({frame: hit, name: 'bass-hit', volume: volume['bass-hit']});
  }
  hypeFrames.forEach(frame => add(frame, 'bass-hit'));
  if (hook) add(0, 'bass-hit');
  add(Math.min(duration, Math.round((payoff ?? duration / fps - 3) * fps)) - fps, 'riser');
  transitions.forEach(frame => add(frame, 'whoosh'));
  marked.forEach(word => add(Math.ceil(word.start * fps), 'pop'));
  chunks.slice(1).forEach(chunk => add(Math.ceil(chunk[0].start * fps), 'click'));
  return cues.sort((a, b) => a.frame - b.frame);
}
