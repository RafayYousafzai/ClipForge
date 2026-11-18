export type Word = {text: string; start: number; end: number};

export type ClipProps = {
  videoSrc: string;
  srcWidth: number;
  srcHeight: number;
  durationSec: number;
  crop: {t: number; x: number}[];
  words: Word[];
  hook: string;
  emphasis: string[];
};
