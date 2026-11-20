export type Word = {text: string; start: number; end: number; probability?: number; speaker?: number; chunkStart?: boolean; marked?: boolean; emoji?: string};

type Position = {cropX?: number; cropY?: number; topX?: number; topY?: number; bottomX?: number; bottomY?: number; cropHeight?: number; topHeight?: number; bottomHeight?: number};
export type Box = [number, number, number, number];
export const outputSizes = {
  vertical: {width: 1080, height: 1920},
  landscape: {width: 1920, height: 1080},
  square: {width: 1080, height: 1080},
} as const;

export type Segment = Position & {
  start: number; end: number; layout: 'single' | 'wide' | 'split' | 'full' | 'stack' | 'gameplay' | 'pip';
  facecam?: Box; face?: Box; fit?: 'crop' | 'contain';
  positions?: (Position & {t: number})[];
};

export type ClipProps = {
  format?: keyof typeof outputSizes;
  videoSrc: string;
  srcWidth: number;
  srcHeight: number;
  durationSec: number;
  segments?: Segment[];
  hookFrame?: number;
  hookFaces?: Record<string, Box[]>;
  payoffSec?: number;
  crop?: {t: number; x: number}[];
  words: Word[];
  hook: string;
  emphasis: string[];
  replayFrames?: [number, number]; // Output frames, exclusive end.
  hypeFrames?: number[];
  cutFrames?: number[];
  style?: 'bold' | 'clean' | 'neon';
  onsetFrames?: number[];
  emphasisFrames?: number[];
  reactionFrames?: number[];
  effects?: 'calm' | 'balanced' | 'hype';
  speech?: [number, number][];
  brand?: {name: string; font: 'Montserrat' | 'Arial' | 'Georgia' | 'Verdana'; primary: string; accent: string; handle: string; logoSrc?: string};
  musicSrc?: string | null;
};
