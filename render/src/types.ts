export type Word = {text: string; start: number; end: number; marked?: boolean; emoji?: string};

type Position = {cropX?: number; cropY?: number; topX?: number; topY?: number; bottomX?: number; bottomY?: number; cropHeight?: number; topHeight?: number; bottomHeight?: number};
export type Segment = Position & {
  start: number; end: number; layout: 'single' | 'wide' | 'split';
  positions?: (Position & {t: number})[];
};

export type ClipProps = {
  videoSrc: string;
  srcWidth: number;
  srcHeight: number;
  durationSec: number;
  segments?: Segment[];
  hookFrame?: number;
  payoffSec?: number;
  crop?: {t: number; x: number}[];
  words: Word[];
  hook: string;
  emphasis: string[];
  cutFrames?: number[];
  style?: 'bold' | 'clean' | 'neon';
  musicSrc?: string | null;
};
