import type {Word} from './types';

export function chunkWords(words: Word[], cuts: number[], fps: number): Word[][] {
  const chunks: Word[][] = [];
  for (const word of words) {
    const group = chunks.at(-1);
    const last = group?.at(-1);
    if (!group || !last || group.length === 3 || /[.,!?;:…]["'”’)]*$/.test(last.text)
        || cuts.some(frame => last.start < frame / fps && frame / fps <= word.start + 1e-6)
        || word.start - last.end > 0.35) {
      chunks.push([word]);
    } else {
      group.push(word);
    }
  }
  return chunks;
}

// cropX is normalized against the entire source, including any embedded webcam.
export function gameplayLeft(panelWidth: number, videoWidth: number, cropX: number) {
  const focus = Math.min(.58, Math.max(.42, cropX));
  return Math.min(0, Math.max(panelWidth - videoWidth, panelWidth / 2 - focus * videoWidth));
}
