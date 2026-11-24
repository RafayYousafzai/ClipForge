import type {ClipProps} from './types';

export type SafeBounds = {
  top: number;
  bottom: number;
  left: number;
  right: number;
  captionWidth: number;
  captionPreferredY: number;
  hookPreferredY: number;
  handleBottomPct: number;
};

/**
 * Platform-safe overlay bounds clearing Instagram Reels, TikTok, and YouTube Shorts chrome:
 * - Top ~14% clears status bar and Reels/Following tabs
 * - Bottom ~25% clears username, description, and trending audio ticker
 * - Horizontal 80% centered clears right-edge Like/Comment/Share buttons cleanly
 */
export function safeBounds(
  format: NonNullable<ClipProps['format']>,
  width: number,
  height: number,
  mode: NonNullable<ClipProps['safeZone']> = format === 'vertical' ? 'social' : 'none',
): SafeBounds {
  if (format === 'vertical' && mode === 'social') {
    return {
      top: Math.round(height * 0.14),
      bottom: Math.round(height * 0.74),
      left: Math.round(width * 0.08),
      right: Math.round(width * 0.92),
      captionWidth: Math.round(width * 0.80),
      captionPreferredY: Math.round(height * 0.65),
      hookPreferredY: Math.round(height * 0.21),
      handleBottomPct: 26,
    };
  }
  const landscape = format === 'landscape';
  return {
    top: Math.round(height * 0.07),
    bottom: Math.round(height * 0.90),
    left: Math.round(width * 0.05),
    right: Math.round(width * 0.95),
    captionWidth: Math.round(width * 0.86),
    captionPreferredY: Math.round(height * (landscape ? 0.78 : 0.72)),
    hookPreferredY: Math.round(height * 0.16),
    handleBottomPct: 9,
  };
}
