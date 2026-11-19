export type Word = {text: string; start: number; end: number; marked?: boolean; emoji?: string};

export type ClipProps = {
  videoSrc: string;
  srcWidth: number;
  srcHeight: number;
  durationSec: number;
  crop: {t: number; x: number}[];
  words: Word[];
  hook: string;
  emphasis: string[];
  cutFrames?: number[];
  style?: 'bold' | 'clean' | 'neon';
  musicSrc?: string | null;
};
