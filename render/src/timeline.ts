import type {Word} from './types';

export function chunkWords(words: Word[], cuts: number[], fps: number): Word[][] {
  const chunks: Word[][] = [];
  for (const word of words) {
    const group = chunks.at(-1);
    const last = group?.at(-1);
    const startsChunk = word.chunkStart ?? (!group || !last || group.length === 3 || /[.,!?;:…]["'”’)]*$/.test(last.text)
        || cuts.some(frame => last.start < frame / fps && frame / fps <= word.start + 1e-6)
        || word.start - last.end > 0.35);
    if (!group || startsChunk) {
      chunks.push([word]);
    } else {
      group.push(word);
    }
  }
  return chunks;
}

export function hasCaptionText(text: string): boolean {
  return (text.match(/[\p{L}\p{N}]/gu)?.length ?? 0) >= 2;
}

// Reveal words progressively, and clear the overlay as soon as speech stops.
export function activeCaption(chunks: Word[][], time: number): Word[] | undefined {
  return chunks.find(chunk => chunk.some(w => w.start <= time && time < w.end)
    && hasCaptionText(chunk.filter(w => w.start <= time).map(w => w.text).join('')));
}

// cropX is normalized against the entire source, including any embedded webcam.
export function gameplayLeft(panelWidth: number, videoWidth: number, cropX: number) {
  const focus = Math.min(.58, Math.max(.42, cropX));
  return Math.min(0, Math.max(panelWidth - videoWidth, panelWidth / 2 - focus * videoWidth));
}
